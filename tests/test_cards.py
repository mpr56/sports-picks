from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from core.models import Confidence, League, Result, Status
from messaging.discord import badges, cards
from tests.conftest import NOW, final, make_game

TZ = ZoneInfo("Australia/Sydney")


def selects(payload):
    out = []

    def walk(n):
        if isinstance(n, list):
            for x in n:
                walk(x)
        elif isinstance(n, dict):
            if n.get("type") == cards.STRING_SELECT:
                out.append(n)
            walk(n.get("components", []))
            walk(n.get("accessory"))

    walk(payload["components"])
    return out


def default_label(select):
    return next((o["label"] for o in select["options"] if o.get("default")), None)


@pytest.fixture(autouse=True)
def no_badges(monkeypatch):
    monkeypatch.setattr(badges, "_load", lambda: {})


# --- options -----------------------------------------------------------------


def test_eleven_options_away_first():
    g = make_game(home="DET", away="DEN")
    opts = cards.select_options(g)
    assert len(opts) == 11
    assert [o["label"] for o in opts[:4]] == ["DEN by 1–3", "DEN by 4–6", "DEN by 7–10", "DEN by 11+"]
    assert opts[4]["value"] == "t:DET:1"
    assert [o["value"] for o in opts[8:]] == ["u:DEN", "u:DET", "u:-"]
    assert not any(o.get("default") for o in opts)


def test_nfl_ranges_in_labels():
    g = make_game(league=League.NFL, home="KC", away="BUF")
    assert [o["label"] for o in cards.select_options(g)[:4]] == [
        "BUF by a field goal (1–3)", "BUF by 1 score (4–8)", "BUF by 2 scores (9–16)", "BUF by 3+ scores (17+)",
    ]


@pytest.mark.parametrize(
    ("fields", "value"),
    [
        (dict(pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=5, pick_margin_text="4–6"), "t:BOS:2"),
        (dict(pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=12, pick_margin_text="12"), "t:BOS:4"),
        (dict(pick="BOS", pick_margin=2), "t:BOS:1"),  # v1/v2 confident pick, no confidence field
        (dict(pick="LAL", confidence=Confidence.UNSURE), "u:LAL"),
        (dict(confidence=Confidence.UNSURE), "u:-"),
        (dict(pick="BOS"), None),  # v1 pick with no margin
        (dict(), None),
    ],
)
def test_selected_value(fields, value):
    assert cards.selected_value(make_game(**fields)) == value


def test_v1_pick_without_margin_shows_in_placeholder():
    g = make_game(pick="BOS")
    (sel,) = selects(cards.slate_card(League.NBA, [g], TZ, NOW))
    assert sel["placeholder"] == "✅ BOS" and default_label(sel) is None


def test_badge_emoji_on_options_and_text(monkeypatch):
    monkeypatch.setattr(badges, "_load", lambda: {"NBA": {"BOS": "111"}})
    g = make_game(home="BOS", away="LAL")
    opts = cards.select_options(g)
    assert "emoji" not in opts[0]  # LAL has no badge
    assert opts[4]["emoji"] == {"id": "111", "name": "nba_bos"}
    assert cards.matchup_text(g) == "**LAL** @ <:nba_bos:111> **BOS**"


# --- text line ---------------------------------------------------------------


def test_game_text_states():
    g = make_game(home="DET", away="DEN", start=NOW + timedelta(hours=4))  # 11:00Z -> 10:00pm Sydney
    assert cards.game_text(g, TZ, NOW) == "**DEN** @ **DET** · 10:00pm"

    g.pick, g.confidence, g.pick_margin, g.pick_margin_text = "DET", Confidence.CONFIDENT, 6, "by 6"
    g.pick_total, g.pick_note = 224, "home"
    assert cards.game_text(g, TZ, NOW).endswith("· DET by 6 · total 224 · 📝")

    g.pick_margin, g.pick_margin_text = 5, "4–6"  # a range: the dropdown already shows it
    assert "DET by" not in cards.game_text(g, TZ, NOW)

    final(g, 110, 104)
    assert "final 104-110" in cards.game_text(g, TZ, NOW)
    g.status = Status.VOID
    assert "postponed" in cards.game_text(g, TZ, NOW)


def test_started_game_is_disabled():
    g = make_game(start=NOW - timedelta(minutes=1))
    payload = cards.slate_card(League.NBA, [g], TZ, NOW)
    (sel,) = selects(payload)
    assert sel["disabled"] and sel["placeholder"] == "🔒 no pick"
    section = payload["components"][0]["components"][2]
    assert section["accessory"]["disabled"]
    assert "🔴 live" in section["components"][0]["content"]


# --- messages + budget -------------------------------------------------------


def test_slate_card_shape():
    games = [make_game(start=NOW + timedelta(hours=i + 1)) for i in range(6)]
    games[0].pick, games[0].confidence = "BOS", Confidence.UNSURE
    payload = cards.slate_card(League.NBA, games, TZ, NOW)
    assert payload["flags"] == cards.IS_COMPONENTS_V2
    (box,) = payload["components"]
    assert box["type"] == cards.CONTAINER and box["accent_color"] == 0xE8713C
    head = box["components"][0]
    assert head["type"] == cards.SECTION and head["accessory"]["label"] == "Injuries"
    assert head["components"][0]["content"].startswith("### 🏀 NBA · ")
    assert head["components"][0]["content"].endswith("\n-# 1 of 6 picked")
    assert cards.count_components(payload["components"]) == cards.MAX_COMPONENTS  # 6 games + Injuries: exactly 40
    assert [s["custom_id"] for s in selects(payload)] == [cards.select_id(g) for g in games]
    assert box["components"][-1]["type"] == cards.ACTION_ROW  # no trailing separator


def test_six_games_per_slate_message():
    games = [make_game(start=NOW + timedelta(hours=1, minutes=i)) for i in range(13)]
    msgs = cards.slate_messages(League.NBA, games, TZ, NOW)
    assert [len(part) for _, part in msgs] == [6, 6, 1]
    for payload, _ in msgs:
        assert cards.fits(payload)


def test_count_components():
    assert cards.count_components([{"type": 17, "components": [
        {"type": 9, "components": [{"type": 10, "content": "x"}], "accessory": {"type": 2}},
        {"type": 1, "components": [{"type": 3, "options": [{"label": "a"}]}]},
    ]}]) == 6


def test_reminder_one_card_per_league():
    nba = make_game(start=NOW + timedelta(hours=2))
    nfl = make_game(start=NOW + timedelta(hours=1), league=League.NFL, home="KC", away="BUF")
    msgs = cards.reminder_messages([nba, nfl], TZ, NOW)
    assert [part[0].league for _, part in msgs] == [League.NBA, League.NFL]
    header = msgs[1][0]["components"][0]["components"][0]["content"]
    assert header.startswith("### ⏰ 🏈 NFL · still unpicked")
    assert msgs[1][0]["components"][0]["accent_color"] == 0x3BA55C


def test_today_mixes_dropdowns_and_text():
    started = make_game(start=NOW - timedelta(hours=1), home="MIA", away="NY")
    open_games = [make_game(start=NOW + timedelta(hours=1, minutes=i)) for i in range(9)]
    nfl = make_game(start=NOW + timedelta(hours=3), league=League.NFL, home="KC", away="BUF")
    payload = cards.today_message([started, *open_games, nfl], TZ, NOW, NOW.date())
    assert cards.fits(payload)
    assert len(payload["components"]) == 2  # NBA + NFL cards
    n = len(selects(payload))
    assert 0 < n < 10
    nba = payload["components"][0]["components"]
    assert "NY @ MIA" in nba[-1]["content"]  # the started game is listed as text
    assert nba[0]["accessory"]["custom_id"].startswith("injuries:NBA:")
    assert "picked" not in nba[0]["components"][0]["content"]  # /today has no count line


def test_today_prefers_unpicked_games():
    games = [make_game(start=NOW + timedelta(hours=1, minutes=i)) for i in range(8)]
    for g in games[:3]:
        g.pick, g.confidence = "BOS", Confidence.CONFIDENT
    payload = cards.today_message(games, TZ, NOW, NOW.date())
    ids = {s["custom_id"] for s in selects(payload)}
    assert all(cards.select_id(g) in ids for g in games[3:])


def test_today_no_games():
    payload = cards.today_message([], TZ, NOW, NOW.date())
    assert "No games." in cards.to_text(payload)


# --- reading a message back -----------------------------------------------------


def test_parse_layout_round_trip():
    games = [make_game(start=NOW + timedelta(hours=1, minutes=i)) for i in range(3)]
    payload = cards.slate_card(League.NBA, games, TZ, NOW)
    (card,) = cards.parse_layout(payload["components"])
    assert card.league == League.NBA and card.show_count
    assert card.title == cards.slate_title(League.NBA, games, TZ)
    assert [i.gid for i in card.items] == [g.gid for g in games]


def test_rebuild_refreshes_state_and_keeps_text_items():
    started = make_game(start=NOW - timedelta(hours=1))
    g = make_game(start=NOW + timedelta(hours=1))
    payload = cards.today_message([started, g], TZ, NOW, NOW.date())
    g.pick, g.confidence, g.pick_margin, g.pick_margin_text = "LAL", Confidence.CONFIDENT, 8.5, "7–10"
    again = cards.rebuild(payload["components"], [g], TZ, NOW)
    (sel,) = selects(again)
    assert default_label(sel) == "LAL by 7–10"
    assert cards.to_text(again).count("@") == 2  # the text-only game survived


def test_parse_layout_ignores_discord_extras():
    echoed = [{"type": 17, "id": 1, "accent_color": 0x3BA55C, "components": [
        {"type": 10, "id": 2, "content": "### 🏈 NFL · Mon 30 Nov\n-# 0 of 1 picked"},
        {"type": 14, "id": 3, "divider": True, "spacing": 1},
        {"type": 9, "id": 4, "components": [{"type": 10, "id": 5, "content": "x"}],
         "accessory": {"type": 2, "id": 6, "custom_id": "note:NFL:401"}},
        {"type": 1, "id": 7, "components": [{"type": 3, "id": 8, "custom_id": "pickselect:NFL:401"}]},
    ]}]
    (card,) = cards.parse_layout(echoed)
    assert card.league == League.NFL and card.items == [cards.GameItem("NFL", "401")]
    assert cards.is_card_message(echoed) and not cards.is_card_message([{"type": 1, "components": []}])


def test_today_text_lines_show_scores_and_results():
    done = final(make_game(NOW - timedelta(hours=3), pick="BOS"), 100, 90)
    done.result = Result.WIN
    live = make_game(NOW - timedelta(minutes=30), status=Status.LIVE, home_score=50, away_score=48)
    upcoming = make_game(NOW + timedelta(hours=1))
    text = cards.to_text(cards.today_message([done, live, upcoming], TZ, NOW, NOW.date()))
    assert "final 90-100 ✅ · picked BOS" in text
    assert "🔴 live 48-50 · not picked" in text
    assert "Pick winner + margin" in text
