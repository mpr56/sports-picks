"""ESPN scoreboard fetch + normalise.

This is the only module that knows the shape of ESPN's (unofficial) API.
Everything downstream works with `Game`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Callable
from zoneinfo import ZoneInfo

import httpx

from core.models import TIE, Game, League, Status, parse_iso

log = logging.getLogger(__name__)

US_EASTERN = ZoneInfo("America/New_York")
BASE_URL = "https://site.api.espn.com/apis/site/v2/sports"
LEAGUE_PATHS: dict[League, str] = {
    League.NBA: "basketball/nba",
    League.NFL: "football/nfl",
}

VOID_STATUS_NAMES = {
    "STATUS_POSTPONED",
    "STATUS_CANCELED",
    "STATUS_CANCELLED",
    "STATUS_ABANDONED",
    "STATUS_FORFEIT",
}


class FixtureParseError(Exception):
    pass


@dataclass
class FetchResult:
    games: list[Game] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


# --- parsing ---------------------------------------------------------------


def map_status(state: str, name: str, completed: bool) -> Status:
    if name in VOID_STATUS_NAMES:
        return Status.VOID
    if state == "post" and (completed or name.startswith("STATUS_FINAL")):
        return Status.FINAL
    if state == "in":
        return Status.LIVE
    if state == "pre":
        return Status.SCHEDULED
    # A 'post' state that is neither final nor void (e.g. suspended). Treat as
    # live so it stays ungraded until ESPN settles it.
    log.warning("unrecognised ESPN status state=%s name=%s", state, name)
    return Status.LIVE


def _score(raw: Any) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(float(raw))
    except (TypeError, ValueError):
        return None


def parse_event(event: dict[str, Any], league: League) -> Game:
    try:
        comp = event["competitions"][0]
        by_side = {c["homeAway"]: c for c in comp["competitors"]}
        home, away = by_side["home"], by_side["away"]
        st = event["status"]["type"]
        status = map_status(st["state"], st["name"], bool(st.get("completed")))
    except (KeyError, IndexError, TypeError) as exc:
        raise FixtureParseError(f"{league} event {event.get('id')}: missing {exc}") from exc

    game = Game(
        league=league,
        event_id=str(event["id"]),
        start_time=parse_iso(event["date"]),
        home=home["team"]["abbreviation"],
        away=away["team"]["abbreviation"],
        home_name=home["team"].get("displayName") or home["team"]["abbreviation"],
        away_name=away["team"].get("displayName") or away["team"]["abbreviation"],
        status=status,
    )

    # ESPN reports "0" before tip-off, so scores only count once play starts.
    if status in (Status.LIVE, Status.FINAL):
        game.home_score = _score(home.get("score"))
        game.away_score = _score(away.get("score"))

    if status == Status.FINAL:
        game.winner = _winner(game, home.get("winner"), away.get("winner"))
    return game


def _winner(game: Game, home_flag: Any, away_flag: Any) -> str | None:
    if home_flag is True:
        return game.home
    if away_flag is True:
        return game.away
    hs, as_ = game.home_score, game.away_score
    if hs is None or as_ is None:
        return None
    if hs == as_:
        return TIE
    return game.home if hs > as_ else game.away


def parse_scoreboard(payload: dict[str, Any], league: League) -> list[Game]:
    events = payload.get("events")
    if not isinstance(events, list):
        raise FixtureParseError(f"{league} scoreboard has no events list")
    return [parse_event(e, league) for e in events]


# --- fetching --------------------------------------------------------------


def us_dates(start: datetime, end: datetime) -> list[date]:
    """US Eastern calendar dates touched by [start, end]."""
    first = start.astimezone(US_EASTERN).date()
    last = end.astimezone(US_EASTERN).date()
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


Getter = Callable[[League, date], dict[str, Any]]


def http_getter(client: httpx.Client | None = None) -> Getter:
    # Keep httpx's default User-Agent: ESPN's edge returns 403 to agents
    # containing "bot" (e.g. "daily-picks-bot/1.0").
    http = client or httpx.Client(timeout=10.0)

    def get(league: League, day: date) -> dict[str, Any]:
        url = f"{BASE_URL}/{LEAGUE_PATHS[league]}/scoreboard"
        resp = http.get(url, params={"dates": day.strftime("%Y%m%d")})
        resp.raise_for_status()
        return resp.json()

    return get


def fetch_window(
    start: datetime,
    end: datetime,
    leagues: list[League],
    getter: Getter | None = None,
) -> FetchResult:
    """All games starting in [start, end]. Per-league failures are collected,
    not raised, so one broken feed doesn't stop the other league."""
    get = getter or http_getter()
    out = FetchResult()
    seen: set[str] = set()
    for league in leagues:
        for day in us_dates(start, end):
            try:
                games = parse_scoreboard(get(league, day), league)
            except Exception as exc:  # noqa: BLE001 - report every failure
                log.exception("fixtures fetch failed league=%s date=%s", league, day)
                out.errors.append(f"{league} {day:%Y-%m-%d}: {type(exc).__name__}: {exc}")
                continue
            for g in games:
                if g.gid not in seen and start <= g.start_time <= end:
                    seen.add(g.gid)
                    out.games.append(g)
    out.games.sort(key=lambda g: g.sk)
    return out
