"""Pure stats functions over graded games."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from core.models import Confidence, Game, League, Record, Result, Stats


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


def compute(games: list[Game], now: datetime, leagues: list[League] | None = None) -> Stats:
    graded = [g for g in games if g.result != Result.PENDING]
    leagues = leagues or sorted({g.league for g in graded})
    week_ago = now - timedelta(days=7)
    return Stats(
        overall=record(graded),
        by_league={lg: record([g for g in graded if g.league == lg]) for lg in leagues},
        last_7_days=record([g for g in graded if g.start_time >= week_ago]),
        streak=streak(graded),
        pushes=sum(g.result == Result.PUSH for g in graded),
        voids=sum(g.result == Result.VOID and g.pick is not None for g in graded),
        no_picks=sum(g.result == Result.NO_PICK for g in graded),
    )


# --- v2: accuracy metrics ----------------------------------------------------
#
# Every metric takes league / period / confidence filters. The headline winner
# record defaults to confident picks only; unsure leans always get their own
# line so they never water it down. Margin and total metrics are per league
# because NBA and NFL scales differ.

PERIODS = ("7d", "30d", "season", "all")
CONFIDENCES = ("confident", "unsure", "all")
WITHIN = {League.NBA: (3, 5, 10), League.NFL: (3, 7, 14)}  # within-X thresholds
CLOSE_MARGIN = {League.NBA: 5, League.NFL: 3}  # predicted margin <= this is "close"
SEASON_START_MONTH = 8  # NFL starts in Sep, NBA in Oct; 1 Aug starts the season year


@dataclass
class MarginStats:
    n: int
    mae: float
    bias: float
    within: dict[int, float]  # threshold -> share of picks (0-1)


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


def margin_stats(games: list[Game], league: League) -> MarginStats | None:
    errs = [g.margin_error for g in games if g.league == league and g.margin_error is not None]
    if not errs:
        return None
    abs_errs = [abs(e) for e in errs]
    return MarginStats(
        n=len(errs),
        mae=_mean(abs_errs),
        bias=_mean(errs),
        within={x: sum(e <= x for e in abs_errs) / len(errs) for x in WITHIN[league]},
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
