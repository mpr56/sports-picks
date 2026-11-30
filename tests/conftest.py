import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.models import Game, League, Result, Status

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 30, 7, 0, tzinfo=timezone.utc)  # 18:00 Sydney (AEDT)


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


_counter = iter(range(1, 10_000))


def make_game(
    start: datetime | None = None,
    league: League = League.NBA,
    home: str = "BOS",
    away: str = "LAL",
    status: Status = Status.SCHEDULED,
    event_id: str | None = None,
    **kw,
) -> Game:
    return Game(
        league=league,
        event_id=event_id or str(400000000 + next(_counter)),
        start_time=start or NOW + timedelta(hours=5),
        home=home,
        away=away,
        home_name=f"{home} Home",
        away_name=f"{away} Away",
        status=status,
        **kw,
    )


def final(game: Game, home_score: int, away_score: int) -> Game:
    game.status = Status.FINAL
    game.home_score, game.away_score = home_score, away_score
    if home_score == away_score:
        game.winner = "TIE"
    else:
        game.winner = game.home if home_score > away_score else game.away
    return game


def graded(result: Result, start: datetime, league: League = League.NBA, pick: str | None = "BOS") -> Game:
    g = make_game(start=start, league=league, pick=pick)
    g.status, g.result = Status.FINAL, result
    return g


@pytest.fixture
def now():
    return NOW
