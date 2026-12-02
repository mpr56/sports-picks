from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from core.config import Config
from core.injuries import Injury, parse_injuries
from core.models import League
from core.store import MemoryStore
from handlers.interactions import ESPN_DOWN, route
from messaging.discord import badges, cards
from tests.conftest import NOW, load, make_game

OWNER = "111"
CFG = Config()
TZ = ZoneInfo(CFG.timezone)
PAYLOAD = load("nba_injuries.json")


@pytest.fixture(autouse=True)
def no_badges(monkeypatch):
    monkeypatch.setattr(badges, "_load", lambda: {})


@pytest.fixture
def store():
    return MemoryStore()


def do(interaction, store, fetch=lambda: PAYLOAD):
    return route(interaction, owner_id=OWNER, store=store, cfg=CFG, now=NOW, fetch_injuries=fetch)


def press(custom_id):
    return {"type": 3, "user": {"id": OWNER}, "data": {"custom_id": custom_id, "component_type": 2}}


# --- parsing -----------------------------------------------------------------------


def test_parse_real_payload():
    report = parse_injuries(PAYLOAD)
    assert len(report) == 27  # teams with nobody hurt aren't listed
    landale = next(i for i in report["ATL"] if i.name == "J. Landale")
    assert (landale.status, landale.part, landale.position, landale.gtd) == ("Out", "Toe", "C", True)
    assert landale.bucket == "gtd"
    assert sum(len(v) for v in report.values()) == 111
    assert all(i.team == team for team, injuries in report.items() for i in injuries)


@pytest.mark.parametrize(
    ("status", "gtd", "bucket"),
    [("Out", False, "out"), ("Out", True, "gtd"), ("Day-To-Day", False, "day-to-day"),
     ("Suspension", False, "suspended"), ("Questionable", False, "other")],
)
def test_buckets(status, gtd, bucket):
    assert Injury("BOS", "J. Doe", "G", status, "Knee", gtd).bucket == bucket


def test_parse_skips_junk():
    assert parse_injuries({}) == {}
    assert parse_injuries({"injuries": [{"injuries": [{"athlete": {}}]}]}) == {}


# --- report ------------------------------------------------------------------------


def test_team_line():
    hurt = [
        Injury("WSH", "B. Coulibaly", "G", "Out", "Knee"),
        Injury("WSH", "K. George", "F", "Day-To-Day", "Illness"),
        Injury("WSH", "A. Sarr", "C", "Out", None),
    ]
    line = cards.team_injury_line(League.NBA, "WSH", hurt)
    assert line == "**WSH** · out: B. Coulibaly (knee), A. Sarr · day-to-day: K. George (illness)"
    assert cards.team_injury_line(League.NBA, "BOS", []) == "**BOS** · none listed"
    assert cards.team_injury_line(League.NBA, "WSH", hurt, cap=1).endswith("· +2 more")


def test_report_covers_both_teams_of_every_nba_game():
    games = [make_game(NOW + timedelta(hours=4 + i), home=h, away=a) for i, (a, h) in
             enumerate([("WSH", "CHA"), ("DEN", "DET"), ("LAL", "HOU")])]
    nfl = make_game(NOW + timedelta(hours=5), league=League.NFL, home="KC", away="BUF")
    payload = cards.injuries_message([*games, nfl], parse_injuries(PAYLOAD), TZ, NOW)
    text = cards.to_text(payload)
    assert text.startswith("### 🩹 NBA injuries · ")
    assert "-# from ESPN at 6:00pm" in text
    assert "WSH @ CHA" in text and "BUF" not in text
    for team in ("WSH", "CHA", "DEN", "DET", "LAL", "HOU"):
        assert f"**{team}** · " in text
    assert "**LAL** · none listed" in text  # LAL isn't in this payload
    assert cards.fits(payload)


def test_whole_league_fits_untrimmed():
    teams = sorted(parse_injuries(PAYLOAD))
    games = [make_game(NOW + timedelta(hours=4), home=teams[i], away=teams[i + 1]) for i in range(0, 26, 2)]
    payload = cards.injuries_message(games, parse_injuries(PAYLOAD), TZ, NOW)
    assert cards.fits(payload) and "more" not in cards.to_text(payload)


def test_report_trims_long_lists_to_fit():
    teams = sorted(parse_injuries(PAYLOAD))[:26]
    report = {t: [Injury(t, f"P. Player{n}", "G", "Out", "Hamstring") for n in range(15)] for t in teams}
    games = [make_game(NOW + timedelta(hours=4), home=teams[i], away=teams[i + 1]) for i in range(0, 26, 2)]
    payload = cards.injuries_message(games, report, TZ, NOW)
    assert cards.fits(payload)
    assert "+" in cards.to_text(payload) and "more" in cards.to_text(payload)


def test_report_with_no_games():
    assert "No NBA games on this slate." in cards.to_text(cards.injuries_message([], {}, TZ, NOW))


# --- button + command ------------------------------------------------------------


def test_nba_cards_get_the_button_nfl_cards_dont():
    nba = make_game(NOW + timedelta(hours=17))  # 11:00am Tue 1 Dec, Sydney
    nfl = make_game(NOW + timedelta(hours=17), league=League.NFL, home="KC", away="BUF")
    nba_head = cards.slate_card(League.NBA, [nba], TZ, NOW)["components"][0]["components"][0]
    assert nba_head["accessory"]["custom_id"] == "injuries:NBA:20261201"
    nfl_head = cards.slate_card(League.NFL, [nfl], TZ, NOW)["components"][0]["components"][0]
    assert nfl_head["type"] == cards.TEXT
    layout = cards.parse_layout(cards.slate_card(League.NBA, [nba], TZ, NOW)["components"])
    assert layout[0].injuries == "injuries:NBA:20261201"  # survives a rebuild after a pick


def test_button_reports_every_nba_game_that_day(store):
    early = make_game(NOW + timedelta(hours=16), home="CHA", away="WSH")
    late = make_game(NOW + timedelta(hours=20), home="SAC", away="NO")  # a different slate chunk
    tomorrow = make_game(NOW + timedelta(hours=40), home="BOS", away="LAL")
    nfl = make_game(NOW + timedelta(hours=17), league=League.NFL, home="TB", away="CAR")
    store.upsert_games([early, late, tomorrow, nfl])
    resp = do(press("injuries:NBA:20261201"), store)
    assert resp["type"] == 4 and resp["data"]["flags"] == cards.IS_COMPONENTS_V2
    text = cards.to_text(resp["data"])
    assert "WSH @ CHA" in text and "NO @ SAC" in text
    assert "LAL @ BOS" not in text and "CAR" not in text


def test_espn_failure_is_a_private_note(store):
    def down():
        raise TimeoutError("slow")

    resp = do(press("injuries:NBA:20261201"), store, fetch=down)
    assert resp["data"]["content"] == ESPN_DOWN and resp["data"]["flags"] & 64


@pytest.mark.parametrize("cid", ["injuries:NFL:20261201", "injuries:NBA:yesterday", "injuries:NBA"])
def test_bad_button_ids(store, cid):
    assert do(press(cid), store)["data"]["content"] == "Unknown button."


def test_injuries_command_uses_current_slate(store):
    g = make_game(NOW + timedelta(hours=5), home="DET", away="DEN")
    later = make_game(NOW + timedelta(hours=30), home="MIA", away="NY")  # tomorrow's slate
    store.upsert_games([g, later])
    resp = do({"type": 2, "user": {"id": OWNER}, "data": {"name": "injuries"}}, store)
    text = cards.to_text(resp["data"])
    assert "DEN @ DET" in text and "NY @ MIA" not in text


def test_command_is_registered():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "scripts" / "register_commands.py"
    spec = importlib.util.spec_from_file_location("register_commands", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert "injuries" in {c["name"] for c in mod.COMMANDS}
