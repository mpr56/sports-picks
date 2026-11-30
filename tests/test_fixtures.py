from datetime import date, datetime, timedelta, timezone

import pytest

from core import fixtures
from core.fixtures import FixtureParseError, fetch_window, map_status, parse_scoreboard, us_dates
from core.models import TIE, League, Status
from tests.conftest import load


def by_id(games):
    return {g.event_id: g for g in games}


def test_nba_day_mixed_final_and_live():
    games = by_id(parse_scoreboard(load("nba_day.json"), League.NBA))
    assert len(games) == 10

    mia_cle = games["401910054"]
    assert (mia_cle.away, mia_cle.home) == ("MIA", "CLE")
    assert mia_cle.away_name == "Miami Heat"
    assert mia_cle.status == Status.FINAL
    assert (mia_cle.home_score, mia_cle.away_score) == (119, 124)
    assert mia_cle.winner == "MIA"
    assert mia_cle.start_time == datetime(2026, 11, 29, 20, 30, tzinfo=timezone.utc)

    live = games["401910059"]
    assert live.status == Status.LIVE
    assert live.winner is None
    assert live.home_score == 99


def test_scheduled_games_have_no_scores():
    games = parse_scoreboard(load("nba_scheduled.json"), League.NBA)
    assert len(games) == 7
    assert all(g.status == Status.SCHEDULED for g in games)
    # ESPN reports "0" pre-game; we must not treat that as a score.
    assert all(g.home_score is None and g.away_score is None and g.winner is None for g in games)


def test_nfl_sunday_including_overtime():
    games = by_id(parse_scoreboard(load("nfl_sunday.json"), League.NFL))
    assert len(games) == 10
    ot = games["401873085"]
    assert ot.status == Status.FINAL
    assert (ot.away, ot.home, ot.away_score, ot.home_score) == ("BAL", "HOU", 23, 26)
    assert ot.winner == "HOU"


def test_postponed_is_void():
    [g] = parse_scoreboard(load("nfl_postponed.json"), League.NFL)
    assert g.status == Status.VOID
    assert g.winner is None and g.home_score is None


def test_tie():
    [g] = parse_scoreboard(load("nfl_tie.json"), League.NFL)
    assert g.status == Status.FINAL
    assert g.winner == TIE
    assert g.home_score == g.away_score == 23


@pytest.mark.parametrize(
    "state,name,completed,expected",
    [
        ("pre", "STATUS_SCHEDULED", False, Status.SCHEDULED),
        ("in", "STATUS_IN_PROGRESS", False, Status.LIVE),
        ("in", "STATUS_END_PERIOD", False, Status.LIVE),
        ("post", "STATUS_FINAL", True, Status.FINAL),
        ("post", "STATUS_FINAL_OT", True, Status.FINAL),
        ("post", "STATUS_POSTPONED", False, Status.VOID),
        ("pre", "STATUS_POSTPONED", False, Status.VOID),
        ("post", "STATUS_CANCELED", False, Status.VOID),
        ("post", "STATUS_SUSPENDED", False, Status.LIVE),
    ],
)
def test_map_status(state, name, completed, expected):
    assert map_status(state, name, completed) == expected


def test_shape_change_raises_parse_error():
    with pytest.raises(FixtureParseError):
        parse_scoreboard({"events": [{"id": "1", "date": "2026-12-01T00:00Z"}]}, League.NBA)
    with pytest.raises(FixtureParseError):
        parse_scoreboard({"sports": []}, League.NBA)


def test_us_dates_covers_sydney_window():
    # 18:00 Sydney Mon 30 Nov = 07:00 UTC = 02:00 ET Mon 30 Nov.
    now = datetime(2026, 11, 30, 7, 0, tzinfo=timezone.utc)
    assert us_dates(now, now + timedelta(hours=24)) == [date(2026, 11, 30), date(2026, 12, 1)]
    assert us_dates(now - timedelta(hours=36), now) == [date(2026, 11, 28), date(2026, 11, 29), date(2026, 11, 30)]


def test_fetch_window_merges_filters_and_dedupes():
    files = {
        (League.NBA, date(2026, 11, 29)): "nba_day.json",
        (League.NBA, date(2026, 11, 30)): "nba_scheduled.json",
        (League.NFL, date(2026, 11, 29)): "nfl_sunday.json",
        (League.NFL, date(2026, 11, 30)): "nfl_monday.json",
    }
    calls = []

    def getter(league, day):
        calls.append((league, day))
        return load(files[(league, day)]) if (league, day) in files else {"events": []}

    start = datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)
    end = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
    result = fetch_window(start, end, [League.NBA, League.NFL], getter)
    assert result.errors == []
    ids = [g.event_id for g in result.games]
    assert len(ids) == len(set(ids))
    assert all(start <= g.start_time <= end for g in result.games)
    # Two late NBA games from the 29th, six NBA + one NFL from the 30th (03:00Z game is outside).
    assert {"401910059", "401910060", "401873086", "401873094"} <= set(ids)
    assert "401910067" not in ids
    assert result.games == sorted(result.games, key=lambda g: g.sk)


def test_fetch_window_collects_errors_per_league():
    def getter(league, day):
        if league == League.NFL:
            raise RuntimeError("boom")
        return load("nba_scheduled.json")

    start = datetime(2026, 11, 30, 23, 0, tzinfo=timezone.utc)
    result = fetch_window(start, start + timedelta(hours=6), [League.NBA, League.NFL], getter)
    assert len(result.games) == 7
    assert result.errors and all(e.startswith("NFL") for e in result.errors)


def test_default_client_user_agent_is_not_blocked(monkeypatch):
    import httpx

    made = {}
    real = httpx.Client

    def spy(*a, **kw):
        made["client"] = real(*a, **kw)
        return made["client"]

    monkeypatch.setattr(fixtures.httpx, "Client", spy)
    fixtures.http_getter()
    assert "bot" not in made["client"].headers["user-agent"].lower()


def test_http_getter_builds_espn_url():
    import httpx

    seen = {}

    def handle(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"events": []})

    get = fixtures.http_getter(httpx.Client(transport=httpx.MockTransport(handle)))
    assert get(League.NFL, date(2026, 11, 29)) == {"events": []}
    assert seen["url"] == "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates=20261129"
