from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.models import League, Status
from messaging.discord import render
from tests.conftest import NOW, make_game

SYD = ZoneInfo("Australia/Sydney")
TUE_1130 = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)  # Tue 1 Dec 11:30am AEDT


def test_fmt_time():
    assert render.fmt_time(TUE_1130, SYD) == "11:30am"
    assert render.fmt_time(TUE_1130 + timedelta(hours=1, minutes=30), SYD) == "1:00pm"
    assert render.fmt_time(datetime(2026, 12, 1, 13, 0, tzinfo=timezone.utc), SYD) == "12:00am"




def test_custom_id_under_100_chars():
    g = make_game(event_id="9" * 20, home="UTAH", away="WSH")
    assert all(len(b["custom_id"]) < 100 for b in render.game_row(g, NOW)["components"])


def test_picked_button_green_other_grey():
    g = make_game(TUE_1130, pick="BOS")
    away, home, _ = render.game_row(g, NOW)["components"]
    assert home["style"] == render.STYLE_SUCCESS and home["label"] == "✅ BOS"
    assert away["style"] == render.STYLE_SECONDARY
    assert not home["disabled"] and not away["disabled"]  # can still switch


def test_started_or_void_games_disabled():
    started = make_game(NOW - timedelta(minutes=1), pick="BOS")
    void = make_game(TUE_1130, status=Status.VOID)
    for g in (started, void):
        assert all(b["disabled"] for b in render.game_row(g, NOW)["components"])
    assert all(b["style"] == render.STYLE_SECONDARY for b in render.game_row(void, NOW)["components"])


def test_components_rejects_more_than_five():
    with pytest.raises(ValueError):
        render.components([make_game() for _ in range(6)], NOW)


def test_game_ids_roundtrip():
    games = [make_game(league=League.NFL) for _ in range(3)]
    rows = render.components(games, NOW)
    assert render.game_ids_in_components(rows) == [("NFL", g.event_id) for g in games]



def test_split_content():
    text = "\n".join(["x" * 900] * 5)
    parts = render.split_content(text)
    assert all(len(p) <= 2000 for p in parts)
    assert "\n".join(parts) == text
