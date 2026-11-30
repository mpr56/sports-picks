"""Choosing which games belong in a run's messages. Pure functions."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from core.models import Game, League, Status


def games_starting_between(games: list[Game], start: datetime, end: datetime) -> list[Game]:
    return sorted((g for g in games if start <= g.start_time < end), key=lambda g: g.sk)


def unsent_slate(games: list[Game], start: datetime, end: datetime) -> list[Game]:
    """Upcoming, pickable games in the window that haven't been sent yet."""
    return [
        g
        for g in games_starting_between(games, start, end)
        if g.discord_message_id is None and g.status == Status.SCHEDULED
    ]


def unpicked_not_started(games: list[Game], now: datetime) -> list[Game]:
    """Games already sent in a slate with no entry at all (an unsure entry counts
    as picked) that can still be picked."""
    return sorted(
        (g for g in games if g.discord_message_id and not g.has_entry and not g.is_locked(now)),
        key=lambda g: g.sk,
    )


def by_league(games: list[Game], order: list[League]) -> list[tuple[League, list[Game]]]:
    groups = [(lg, [g for g in games if g.league == lg]) for lg in order]
    return [(lg, gs) for lg, gs in groups if gs]


def chunk(games: list[Game], size: int) -> list[list[Game]]:
    return [games[i : i + size] for i in range(0, len(games), size)]


def last_run_at(now: datetime, run_time: time, tz: ZoneInfo) -> datetime:
    """Most recent local occurrence of run_time at or before now."""
    local = now.astimezone(tz)
    candidate = datetime.combine(local.date(), run_time, tzinfo=tz)
    if candidate > local:
        candidate = datetime.combine(local.date() - timedelta(days=1), run_time, tzinfo=tz)
    return candidate


def today_window(now: datetime, evening: time, tz: ZoneInfo, hours: int) -> tuple[datetime, datetime]:
    """The window covered by the most recent evening slate."""
    start = last_run_at(now, evening, tz)
    return start, start + timedelta(hours=hours)
