"""Pure stats functions over graded games."""

from __future__ import annotations

from datetime import datetime, timedelta

from core.models import Game, League, Record, Result, Stats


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
