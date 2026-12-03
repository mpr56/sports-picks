from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from core.config import Config
from core.models import Confidence, League, SentMessage
from core.store import MemoryStore
from handlers.interactions import note_fields, route, select_fields
from messaging.discord import badges, cards
from tests.conftest import NOW, make_game

OWNER = "111"
CFG = Config()
TZ = ZoneInfo(CFG.timezone)


@pytest.fixture(autouse=True)
def no_badges(monkeypatch):
    monkeypatch.setattr(badges, "_load", lambda: {})


@pytest.fixture
def store():
    return MemoryStore()


def do(interaction, store, **kw):
    return route(interaction, owner_id=OWNER, store=store, cfg=CFG, now=NOW, **kw)


def card_msg(games, message_id="m1"):
    return {"id": message_id, "components": cards.slate_card(games[0].league, games, TZ, NOW)["components"]}


def choose(game, value, games=None, message_id="m1"):
    return {
        "type": 3,
        "user": {"id": OWNER},
        "channel_id": "dm-1",
        "data": {"custom_id": cards.select_id(game), "component_type": 3, "values": [value]},
        "message": card_msg(games or [game], message_id),
    }


def note_click(game):
    return {"type": 3, "user": {"id": OWNER}, "data": {"custom_id": cards.note_id(game), "component_type": 2},
            "message": card_msg([game])}


def note_submit(game, games=None, message_id="m1", **values):
    rows = [{"type": 1, "components": [{"type": 4, "custom_id": k, "value": v}]} for k, v in values.items()]
    return {
        "type": 5,
        "user": {"id": OWNER},
        "channel_id": "dm-1",
        "data": {"custom_id": f"notemodal:{game.league}:{game.event_id}", "components": rows},
        "message": card_msg(games or [game], message_id),
    }


def selected(payload, game):
    for sel in _selects(payload):
        if sel["custom_id"] == cards.select_id(game):
            return next((o["label"] for o in sel["options"] if o.get("default")), None)
    raise AssertionError("no select for game")


def _selects(payload):
    out = []

    def walk(n):
        if isinstance(n, list):
            for x in n:
                walk(x)
        elif isinstance(n, dict):
            if n.get("type") == cards.STRING_SELECT:
                out.append(n)
            walk(n.get("components", []))

    walk(payload["components"])
    return out


# --- dropdown ----------------------------------------------------------------


def test_range_pick_saves_midpoint_and_updates_card(store):
    a, b = make_game(home="DET", away="DEN"), make_game(start=NOW + timedelta(hours=6))
    store.upsert_games([a, b])
    resp = do(choose(a, "t:DET:2", [a, b]), store)
    assert resp["type"] == 7
    assert resp["data"]["flags"] == cards.IS_COMPONENTS_V2
    assert selected(resp["data"], a) == "DET by 4–6"
    assert selected(resp["data"], b) is None
    assert "1 of 2 picked" in cards.to_text(resp["data"])
    g = store.get_game(a.league, a.event_id)
    assert (g.pick, g.confidence, g.pick_margin, g.pick_margin_text) == ("DET", Confidence.CONFIDENT, 5, "4–6")
    assert g.picked_at == NOW


def test_nfl_range(store):
    g = make_game(league=League.NFL, home="KC", away="BUF")
    store.upsert_games([g])
    do(choose(g, "t:BUF:3"), store)
    saved = store.get_game(g.league, g.event_id)
    assert (saved.pick, saved.pick_margin, saved.pick_margin_text) == ("BUF", 12.5, "9–16")


@pytest.mark.parametrize(("value", "pick"), [("u:LAL", "LAL"), ("u:-", None)])
def test_unsure_options(store, value, pick):
    g = make_game()
    store.upsert_games([g])
    do(choose(g, value), store)
    saved = store.get_game(g.league, g.event_id)
    assert (saved.pick, saved.confidence, saved.pick_margin) == (pick, Confidence.UNSURE, None)
    assert saved.has_entry


def test_dropdown_keeps_note_and_total(store):
    g = make_game()
    store.upsert_games([g])
    do(choose(g, "t:BOS:1"), store)
    do(note_submit(g, note_text="home cooking", total_text="224"), store)
    do(choose(g, "u:LAL"), store)
    saved = store.get_game(g.league, g.event_id)
    assert (saved.pick, saved.confidence) == ("LAL", Confidence.UNSURE)
    assert (saved.pick_note, saved.pick_total, saved.pick_total_text) == ("home cooking", 224, "224")


@pytest.mark.parametrize("value", ["t:MIA:1", "t:BOS:9", "t:BOS:x", "u:MIA", "zzz", ""])
def test_bad_values_rejected(store, value):
    g = make_game()
    store.upsert_games([g])
    resp = do(choose(g, value), store)
    assert resp["data"]["flags"] & 64
    assert not store.get_game(g.league, g.event_id).has_entry


def test_dropdown_after_tipoff_is_locked(store):
    g = make_game(start=NOW - timedelta(minutes=1))
    store.upsert_games([g])
    resp = do(choose(g, "t:BOS:1"), store)
    assert "locked" in resp["data"]["content"]
    assert store.get_game(g.league, g.event_id).pick is None


def test_dropdown_from_reminder_syncs_slate(store):
    a, b = make_game(), make_game(start=NOW + timedelta(hours=6))
    store.upsert_games([a, b])
    store.save_message_ids([SentMessage("slate-1", [a, b])])
    synced = []
    do(choose(a, "t:BOS:1", message_id="reminder-1"), store, update_slate=lambda mid, gs: synced.append((mid, gs)))
    (mid, games), = synced
    assert mid == "slate-1" and {g.gid for g in games} == {a.gid, b.gid}
    assert next(g for g in games if g.gid == a.gid).pick == "BOS"


def test_dropdown_on_today_message_keeps_layout(store):
    started = make_game(start=NOW - timedelta(hours=1), home="MIA", away="NY")
    g = make_game()
    store.upsert_games([started, g])
    msg = cards.today_message([started, g], TZ, NOW, NOW.date())
    interaction = choose(g, "t:LAL:4")
    interaction["message"] = {"id": "today", "components": msg["components"]}
    resp = do(interaction, store)
    text = cards.to_text(resp["data"])
    assert "NY @ MIA" in text and "LAL by 11+" in text
    assert "📅" in text


# --- Note --------------------------------------------------------------------


def test_note_button_opens_prefilled_modal(store):
    g = make_game()
    store.upsert_games([g])
    do(choose(g, "t:BOS:2"), store)
    do(note_submit(g, total_text="220", note_text="rest edge"), store)
    resp = do(note_click(g), store)
    assert resp["type"] == 9
    fields = {c["components"][0]["custom_id"]: c["components"][0].get("value") for c in resp["data"]["components"]}
    assert fields == {"margin_text": None, "total_text": "220", "note_text": "rest edge"}  # range not prefilled
    assert resp["data"]["custom_id"] == f"notemodal:NBA:{g.event_id}"


def test_note_button_locked(store):
    g = make_game(start=NOW - timedelta(minutes=5))
    store.upsert_games([g])
    assert "locked" in do(note_click(g), store)["data"]["content"]


def test_exact_margin_overrides_range(store):
    g = make_game()
    store.upsert_games([g])
    do(choose(g, "t:BOS:2"), store)
    resp = do(note_submit(g, margin_text="by 9", total_text="", note_text=""), store)
    assert resp["type"] == 7
    saved = store.get_game(g.league, g.event_id)
    assert (saved.pick_margin, saved.pick_margin_text) == (9, "by 9")
    assert selected(resp["data"], g) == "BOS by 7–10"  # the range containing 9
    assert "BOS by 9" in cards.to_text(resp["data"])
    # The modal now prefills the exact margin, and clearing it drops back to that range.
    modal = do(note_click(g), store)["data"]
    assert modal["components"][0]["components"][0]["value"] == "by 9"
    do(note_submit(g, margin_text=""), store)
    saved = store.get_game(g.league, g.event_id)
    assert (saved.pick_margin, saved.pick_margin_text) == (8.5, "7–10")


def test_margin_without_team_is_ignored_with_note(store):
    g = make_game()
    store.upsert_games([g])
    edits = []
    resp = do(note_submit(g, margin_text="6", note_text="cant call it"), store,
              edit_message=lambda ch, mid, p: edits.append((ch, mid, p)))
    assert resp["data"]["content"] == "pick a team first to set a margin, saved the rest"
    saved = store.get_game(g.league, g.event_id)
    assert saved.pick_note == "cant call it" and saved.pick_margin is None
    assert not saved.has_entry  # a note alone isn't a pick: the 04:00 reminder still fires
    (ch, mid, payload), = edits
    assert (ch, mid) == ("dm-1", "m1") and payload["flags"] == cards.IS_COMPONENTS_V2


def test_bad_total_keeps_old_total(store):
    g = make_game()
    store.upsert_games([g])
    do(note_submit(g, total_text="224"), store)
    resp = do(note_submit(g, total_text="12"), store)
    assert "totals are 150-300" in resp["data"]["content"]
    assert store.get_game(g.league, g.event_id).pick_total == 224


def test_note_submitted_after_tipoff(store):
    g = make_game(start=NOW - timedelta(seconds=1))
    store.upsert_games([g])
    assert "locked" in do(note_submit(g, note_text="x"), store)["data"]["content"]


def test_note_on_unsure_lean_can_set_margin():
    g = make_game(pick="LAL", confidence=Confidence.UNSURE)
    fields, notes = note_fields(g, {"margin_text": "2"})
    assert notes == [] and fields["pick_margin"] == 2


def test_note_fields_only_touch_details():
    g = make_game(pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=5, pick_margin_text="4–6")
    fields, _ = note_fields(g, {"margin_text": "", "total_text": "", "note_text": " "})
    assert fields == {"pick_note": None, "pick_total": None, "pick_total_text": None}


def test_select_fields_shape():
    g = make_game()
    assert select_fields("t:LAL:1", g, NOW)["pick_margin_text"] == "1–3"
    assert select_fields("u:-", g, NOW)["pick"] is None
    assert select_fields(None, g, NOW) is None


# --- v2 messages still work after the upgrade -----------------------------------------


def test_v2_button_still_opens_v2_modal(store):
    g = make_game()
    store.upsert_games([g])
    click = {"type": 3, "user": {"id": OWNER}, "data": {"custom_id": f"pick:NBA:{g.event_id}:BOS", "component_type": 2}}
    assert do(click, store)["data"]["custom_id"] == f"pickmodal:NBA:{g.event_id}:BOS"
