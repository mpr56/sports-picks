from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from core.models import League, Status
from core.slate import (
    by_league,
    chunk,
    games_starting_between,
    last_run_at,
    today_window,
    unpicked_not_started,
    unsent_slate,
)
from tests.conftest import NOW, make_game

SYD = ZoneInfo("Australia/Sydney")


def test_window_is_half_open_and_sorted():
    a = make_game(NOW + timedelta(hours=3))
    b = make_game(NOW + timedelta(hours=1))
    edge = make_game(NOW + timedelta(hours=24))
    before = make_game(NOW - timedelta(minutes=1))
    assert games_starting_between([a, b, edge, before], NOW, NOW + timedelta(hours=24)) == [b, a]


def test_unsent_slate_skips_sent_and_void():
    fresh = make_game(NOW + timedelta(hours=2))
    sent = make_game(NOW + timedelta(hours=2), discord_message_id="m1")
    void = make_game(NOW + timedelta(hours=2), status=Status.VOID)
    assert unsent_slate([fresh, sent, void], NOW, NOW + timedelta(hours=24)) == [fresh]


def test_unpicked_not_started():
    ok = make_game(NOW + timedelta(hours=2), discord_message_id="m1")
    picked = make_game(NOW + timedelta(hours=2), discord_message_id="m1", pick="BOS")
    started = make_game(NOW - timedelta(minutes=5), discord_message_id="m1")
    never_sent = make_game(NOW + timedelta(hours=2))
    void = make_game(NOW + timedelta(hours=2), discord_message_id="m1", status=Status.VOID)
    assert unpicked_not_started([ok, picked, started, never_sent, void], NOW) == [ok]


def test_by_league_respects_order_and_drops_empty():
    nba = make_game(league=League.NBA)
    nfl = make_game(league=League.NFL)
    assert by_league([nba, nfl], [League.NFL, League.NBA]) == [(League.NFL, [nfl]), (League.NBA, [nba])]
    assert by_league([nba], [League.NFL, League.NBA]) == [(League.NBA, [nba])]


def test_chunk():
    games = [make_game() for _ in range(12)]
    assert [len(c) for c in chunk(games, 5)] == [5, 5, 2]


def test_last_run_at_handles_before_and_after_run_time():
    evening = time(18, 0)
    after = datetime(2026, 11, 30, 8, 0, tzinfo=timezone.utc)  # 19:00 Sydney
    before = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)  # 17:00 Sydney
    assert last_run_at(after, evening, SYD).isoformat() == "2026-11-30T18:00:00+11:00"
    assert last_run_at(before, evening, SYD).isoformat() == "2026-11-29T18:00:00+11:00"


def test_today_window_across_dst():
    # Sydney DST starts 4 Oct 2026; the 18:00 local time must stay 18:00 local.
    now = datetime(2026, 10, 4, 9, 0, tzinfo=timezone.utc)  # 20:00 AEDT
    start, end = today_window(now, time(18, 0), SYD, 24)
    assert start.astimezone(SYD).hour == 18
    assert end - start == timedelta(hours=24)


def test_unsure_entry_counts_as_picked_for_reminder():
    from core.models import Confidence

    unsure_no_lean = make_game(NOW + timedelta(hours=2), discord_message_id="m1", confidence=Confidence.UNSURE)
    untouched = make_game(NOW + timedelta(hours=2), discord_message_id="m1")
    assert unpicked_not_started([unsure_no_lean, untouched], NOW) == [untouched]
