"""Pure stats functions over graded games."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from core.grading import margin_for
from core.models import Confidence, Game, League, Record, Result
from core.parse import range_by_label


def record(games: list[Game]) -> Record:
    r = Record()
    for g in games:
        if g.result == Result.WIN:
            r.wins += 1
        elif g.result == Result.LOSS:
            r.losses += 1
    return r


def streak(games: list[Game]) -> str | None:
    """Current run of wins or losses, newest first. Pushes/voids/no-picks are skipped."""
    decided = [g for g in sorted(games, key=lambda g: g.start_time) if g.result in (Result.WIN, Result.LOSS)]
    if not decided:
        return None
    last = decided[-1].result
    n = 0
    for g in reversed(decided):
        if g.result != last:
            break
        n += 1
    return f"{'W' if last == Result.WIN else 'L'}{n}"


# --- accuracy metrics --------------------------------------------------------
#
# Every metric takes league / period / confidence filters. The headline winner
# record defaults to confident picks only; unsure leans always get their own
# line so they never water it down. Margin and total metrics are per league
# because NBA and NFL scales differ.

PERIODS = ("7d", "30d", "season", "all")
CONFIDENCES = ("confident", "unsure", "all")
WITHIN = {League.NBA: (3, 5, 10), League.NFL: (3, 8, 16)}  # within-X thresholds
# NFL thresholds are a field goal, one score and two scores (a score is up to 8).
WITHIN_NAMES = {League.NFL: {3: "a field goal", 8: "1 score", 16: "2 scores"}}
CLOSE_MARGIN = {League.NBA: 5, League.NFL: 8}  # predicted margin <= this is "close" (NFL: one score)
SEASON_START_MONTH = 8  # NFL starts in Sep, NBA in Oct; 1 Aug starts the season year


@dataclass
class MarginStats:
    n: int
    mae: float
    bias: float
    within: dict[int, float]  # threshold -> share of picks (0-1)
    range_n: int = 0  # picks made from a dropdown range (exact margins excluded)
    range_hit: float | None = None  # share of those where the real margin landed in the range


@dataclass
class TotalStats:
    n: int
    mae: float
    bias: float


@dataclass
class Summary:
    league: League | None
    period: str
    confidence: str
    winners: Record
    unsure_leans: Record
    unsure_skipped: int
    unsure_rate: float | None
    margins: dict[League, MarginStats] = field(default_factory=dict)
    totals: dict[League, TotalStats] = field(default_factory=dict)
    close: Record = field(default_factory=Record)
    blowout: Record = field(default_factory=Record)
    with_note: Record = field(default_factory=Record)
    without_note: Record = field(default_factory=Record)
    streak: str | None = None


def season_start(now: datetime) -> datetime:
    year = now.year if now.month >= SEASON_START_MONTH else now.year - 1
    return datetime(year, SEASON_START_MONTH, 1, tzinfo=timezone.utc)


def period_start(period: str, now: datetime) -> datetime | None:
    if period == "7d":
        return now - timedelta(days=7)
    if period == "30d":
        return now - timedelta(days=30)
    if period == "season":
        return season_start(now)
    if period == "all":
        return None
    raise ValueError(f"unknown period {period!r}")


def matches_confidence(g: Game, confidence: str) -> bool:
    if confidence == "all":
        return g.has_entry
    return g.effective_confidence == Confidence(confidence)


def in_scope(games: list[Game], now: datetime, league: League | None = None, period: str = "all") -> list[Game]:
    """Graded games for a league and period, oldest first."""
    since = period_start(period, now)
    return sorted(
        (
            g
            for g in games
            if g.result != Result.PENDING
            and (league is None or g.league == league)
            and (since is None or g.start_time >= since)
        ),
        key=lambda g: g.start_time,
    )


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs)


def range_hit(g: Game) -> bool | None:
    """Did the real margin land in the range I picked? None if it wasn't a range pick."""
    r = range_by_label(g.pick_margin_text, g.league)
    if r is None or not g.pick or g.result not in (Result.WIN, Result.LOSS, Result.PUSH):
        return None
    return r.contains(margin_for(g, g.pick))


def margin_stats(games: list[Game], league: League) -> MarginStats | None:
    errs = [g.margin_error for g in games if g.league == league and g.margin_error is not None]
    if not errs:
        return None
    abs_errs = [abs(e) for e in errs]
    hits = [h for g in games if g.league == league and (h := range_hit(g)) is not None]
    return MarginStats(
        n=len(errs),
        mae=_mean(abs_errs),
        bias=_mean(errs),
        within={x: sum(e <= x for e in abs_errs) / len(errs) for x in WITHIN[league]},
        range_n=len(hits),
        range_hit=sum(hits) / len(hits) if hits else None,
    )


def total_stats(games: list[Game], league: League) -> TotalStats | None:
    errs = [g.total_error for g in games if g.league == league and g.total_error is not None]
    if not errs:
        return None
    return TotalStats(n=len(errs), mae=_mean([abs(e) for e in errs]), bias=_mean(errs))


def summarize(
    games: list[Game],
    now: datetime,
    league: League | None = None,
    period: str = "all",
    confidence: str = "confident",
    leagues: list[League] | None = None,
) -> Summary:
    scope = in_scope(games, now, league, period)
    entries = [g for g in scope if g.has_entry and g.result != Result.VOID]
    chosen = [g for g in scope if matches_confidence(g, confidence)]
    unsure = [g for g in entries if g.effective_confidence == Confidence.UNSURE]
    leagues = [league] if league else (leagues or sorted({g.league for g in scope}))

    with_margin = [g for g in chosen if g.pick_margin is not None]
    margins = {lg: m for lg in leagues if (m := margin_stats(chosen, lg))}
    totals = {lg: t for lg in leagues if (t := total_stats(chosen, lg))}
    return Summary(
        league=league,
        period=period,
        confidence=confidence,
        winners=record(chosen),
        unsure_leans=record([g for g in unsure if g.pick]),
        unsure_skipped=sum(g.result == Result.UNSURE_SKIP for g in scope),
        unsure_rate=len(unsure) / len(entries) if entries else None,
        margins=margins,
        totals=totals,
        close=record([g for g in with_margin if g.pick_margin <= CLOSE_MARGIN[g.league]]),
        blowout=record([g for g in with_margin if g.pick_margin > CLOSE_MARGIN[g.league]]),
        with_note=record([g for g in chosen if g.pick_note]),
        without_note=record([g for g in chosen if not g.pick_note]),
        streak=streak(chosen),
    )


HISTORY_FILTERS = ("all", "misses", "unsure")


def history(games: list[Game], n: int = 10, filter: str = "all") -> list[Game]:
    """Most recent graded entries, newest first. 'misses' = losses (confident or
    leaned), 'unsure' = anything marked unsure."""
    if filter not in HISTORY_FILTERS:
        raise ValueError(f"unknown filter {filter!r}")
    picked = [g for g in games if g.result != Result.PENDING and g.has_entry]
    if filter == "misses":
        picked = [g for g in picked if g.result == Result.LOSS]
    elif filter == "unsure":
        picked = [g for g in picked if g.effective_confidence == Confidence.UNSURE]
    return sorted(picked, key=lambda g: g.start_time, reverse=True)[:n]
