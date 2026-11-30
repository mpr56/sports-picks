from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.models import League, Record, Result, Stats, Status
from messaging.discord import render
from tests.conftest import NOW, final, make_game

SYD = ZoneInfo("Australia/Sydney")
TUE_1130 = datetime(2026, 12, 1, 0, 30, tzinfo=timezone.utc)  # Tue 1 Dec 11:30am AEDT


def stats(**kw):
    base = dict(
        overall=Record(41, 29),
        by_league={League.NBA: Record(35, 22), League.NFL: Record(6, 7)},
        last_7_days=Record(12, 6),
        streak="W3",
    )
    base.update(kw)
    return Stats(**base)


def test_fmt_time():
    assert render.fmt_time(TUE_1130, SYD) == "11:30am"
    assert render.fmt_time(TUE_1130 + timedelta(hours=1, minutes=30), SYD) == "1:00pm"
    assert render.fmt_time(datetime(2026, 12, 1, 13, 0, tzinfo=timezone.utc), SYD) == "12:00am"


def test_slate_single_chunk():
    g = make_game(TUE_1130)
    [(payload, part)] = render.slate_messages(League.NBA, [g], SYD, NOW)
    assert payload["content"] == "🏀 NBA · Tue 1 Dec\n\nLAL @ BOS · 11:30am"
    [row] = payload["components"]
    away, home, unsure = row["components"]
    assert (away["label"], home["label"], unsure["label"]) == ("LAL", "BOS", "🤷 unsure")
    assert unsure["custom_id"] == f"unsure:NBA:{g.event_id}" and unsure["style"] == render.STYLE_SECONDARY
    assert away["custom_id"] == f"pick:NBA:{g.event_id}:LAL"
    assert away["style"] == home["style"] == render.STYLE_PRIMARY
    assert not away["disabled"]
    assert part == [g]


def test_slate_chunks_into_fives_with_counter():
    games = [make_game(TUE_1130 + timedelta(minutes=i)) for i in range(11)]
    msgs = render.slate_messages(League.NFL, games, SYD, NOW)
    assert [len(p["components"]) for p, _ in msgs] == [5, 5, 1]
    assert msgs[0][0]["content"].startswith("🏈 NFL · Tue 1 Dec\n1/3\n\n")
    assert "\n3/3\n" in msgs[2][0]["content"]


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


def test_reminder():
    a = make_game(TUE_1130 + timedelta(hours=1, minutes=30), home="PHX", away="DEN")
    b = make_game(datetime(2026, 11, 30, 18, 0, tzinfo=timezone.utc), league=League.NFL, home="BUF", away="KC")
    [(payload, _)] = render.reminder_messages([a, b], SYD, NOW)
    assert payload["content"] == "⏰ 2 games still unpicked\n🏀 DEN @ PHX · 1:00pm\n🏈 KC @ BUF · 5:00am"
    assert len(payload["components"]) == 2


def test_results_message_matches_brief():
    mon = datetime(2026, 11, 30, 0, 30, tzinfo=timezone.utc)  # Mon 30 Nov Sydney
    win1 = final(make_game(mon, pick="BOS"), 112, 104)
    win2 = final(make_game(mon, home="PHX", away="DEN", pick="DEN"), 115, 120)
    loss = final(make_game(mon, home="NYK", away="MIA", pick="MIA"), 101, 98)
    nfl = final(make_game(mon, league=League.NFL, home="BUF", away="KC", pick="KC"), 20, 27)
    nopick = final(make_game(mon, home="CHA", away="WSH"), 100, 90)
    for g, r in ((win1, Result.WIN), (win2, Result.WIN), (loss, Result.LOSS), (nfl, Result.WIN), (nopick, Result.NO_PICK)):
        g.result = r

    [payload] = render.results_messages([win1, win2, loss, nfl, nopick], stats(), SYD)
    lines = payload["content"].split("\n")
    assert lines[0] == "📊 Results · Mon 30 Nov: 3/4 (75%)"
    assert "✅ BOS 112 - 104 LAL (had BOS)" in lines
    assert "✅ DEN 120 - 115 PHX (had DEN)" in lines
    assert "❌ MIA 98 - 101 NYK (had MIA)" in lines
    assert "✅ KC 27 - 20 BUF (had KC)" in lines
    assert "➖ 1 no pick" in lines
    assert payload["content"].endswith(
        "\n\nOverall: 41-29 (58.6%)\nNBA 35-22 · NFL 6-7\nLast 7 days: 12-6 · Streak: W3"
    )


def test_results_push_and_void_lines():
    tie = final(make_game(NOW, league=League.NFL, pick="BOS"), 20, 20)
    tie.result = Result.PUSH
    void = make_game(NOW, pick="LAL", status=Status.VOID, result=Result.VOID)
    [payload] = render.results_messages([tie, void], stats(streak=None), SYD)
    assert payload["content"].startswith("📊 Results · Mon 30 Nov: 0/0\n")
    assert "🟰 BOS 20 - 20 LAL (had BOS) · push" in payload["content"]
    assert "🚫 LAL @ BOS · void (had LAL)" in payload["content"]
    assert "Streak" not in payload["content"]


def test_split_content():
    text = "\n".join(["x" * 900] * 5)
    parts = render.split_content(text)
    assert all(len(p) <= 2000 for p in parts)
    assert "\n".join(parts) == text


def test_stats_text():
    text = render.stats_text(stats(pushes=1, no_picks=4))
    assert "Overall: 41-29 (58.6%)" in text
    assert "NBA 35-22 (61.4%) · NFL 6-7 (46.2%)" in text
    assert "Streak: W3" in text
    assert "No picks 4" in text


def test_today_message_buttons_only_for_open_games():
    done = final(make_game(NOW - timedelta(hours=3), pick="BOS"), 100, 90)
    done.result = Result.WIN
    live = make_game(NOW - timedelta(minutes=30), status=Status.LIVE, home_score=50, away_score=48)
    upcoming = [make_game(NOW + timedelta(hours=h)) for h in range(1, 8)]
    payload = render.today_message([done, live, *upcoming], SYD, NOW, NOW.date())
    assert "final 90-100 ✅ · picked BOS" in payload["content"]
    assert "🔴 live 48-50 · not picked" in payload["content"]
    assert len(payload["components"]) == 5
    assert "Buttons shown for 5 of 7 open games" in payload["content"]
