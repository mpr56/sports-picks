import base64
import json
from datetime import timedelta

import pytest
from nacl.signing import SigningKey

from core.config import Config, Secrets
from core.models import Confidence, League, Result, SentMessage, Status
from core.store import MemoryStore
from handlers import interactions as handler_mod
from handlers.interactions import route
from messaging.discord import render
from messaging.discord.interactions import parse_pick, verify_signature
from tests.conftest import NOW, final, make_game

OWNER = "111"
CFG = Config()
KEY = SigningKey.generate()
PUBLIC_HEX = KEY.verify_key.encode().hex()


def sign(body: bytes, ts: str = "1700000000") -> dict:
    return {"x-signature-ed25519": KEY.sign(ts.encode() + body).signature.hex(), "x-signature-timestamp": ts}


def click(game, team, message_id="m1", rows=None, user=OWNER):
    return {
        "type": 3,
        "user": {"id": user},
        "data": {"custom_id": f"pick:{game.league}:{game.event_id}:{team}", "component_type": 2},
        "message": {"id": message_id, "components": rows if rows is not None else render.components([game], NOW)},
    }


@pytest.fixture
def store():
    return MemoryStore()


def do(interaction, store, **kw):
    return route(interaction, owner_id=OWNER, store=store, cfg=CFG, now=NOW, **kw)


# --- signature ---------------------------------------------------------------


def test_verify_signature():
    body = b'{"type":1}'
    h = sign(body)
    assert verify_signature(PUBLIC_HEX, h["x-signature-ed25519"], h["x-signature-timestamp"], body)
    assert not verify_signature(PUBLIC_HEX, h["x-signature-ed25519"], h["x-signature-timestamp"], body + b" ")
    assert not verify_signature(PUBLIC_HEX, "zz", "1", body)


def test_parse_pick():
    assert parse_pick("pick:NBA:401:BOS").team == "BOS"
    assert parse_pick("pick:NBA::BOS") is None
    assert parse_pick("other") is None


# --- routing -----------------------------------------------------------------


def test_ping():
    assert route({"type": 1}, owner_id=OWNER, store=MemoryStore(), cfg=CFG, now=NOW) == {"type": 1}


def test_other_user_rejected(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(click(g, "BOS", user="999"), store)
    assert resp["type"] == 4 and resp["data"]["flags"] == 64
    assert store.get_game(g.league, g.event_id).pick is None


def modal_submit(game, kind="pickmodal", team="BOS", values=None, message_id="m1", rows=None, user=OWNER):
    cid = f"{kind}:{game.league}:{game.event_id}" + (f":{team}" if kind == "pickmodal" else "")
    fields = [{"type": 1, "components": [{"type": 4, "custom_id": k, "value": v}]} for k, v in (values or {}).items()]
    return {
        "type": 5,
        "user": {"id": user},
        "channel_id": "dm-1",
        "data": {"custom_id": cid, "components": fields},
        "message": {
            "id": message_id,
            "channel_id": "dm-1",
            "components": rows if rows is not None else render.components([game], NOW),
        },
    }


def unsure_click(game):
    return {"type": 3, "user": {"id": OWNER}, "data": {"custom_id": f"unsure:{game.league}:{game.event_id}"}}


def test_team_button_opens_pick_modal(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(click(g, "BOS"), store)
    assert resp["type"] == 9
    assert resp["data"]["custom_id"] == f"pickmodal:NBA:{g.event_id}:BOS"
    assert resp["data"]["title"] == "BOS to beat LAL"
    assert store.get_game(g.league, g.event_id).pick is None  # nothing saved on click


def test_unsure_button_opens_unsure_modal(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(unsure_click(g), store)
    assert resp["type"] == 9 and resp["data"]["custom_id"] == f"unsuremodal:NBA:{g.event_id}"


def test_button_on_started_game_is_locked(store):
    g = make_game(NOW - timedelta(minutes=1))
    store.upsert_games([g])
    assert do(unsure_click(g), store)["data"]["content"] == "🔒 locked, game already started"


def test_pick_modal_submit_saves_everything_and_updates_message(store):
    a, b = make_game(NOW + timedelta(hours=2)), make_game(NOW + timedelta(hours=3), home="PHX", away="DEN")
    store.upsert_games([a, b])
    rows = render.components([a, b], NOW)
    values = {"margin_text": "by 6", "total_text": "224", "note_text": "tatum back, lakers on a b2b"}
    resp = do(modal_submit(a, values=values, rows=rows), store)
    assert resp["type"] == 7
    first, second = resp["data"]["components"]
    assert [x["label"] for x in first["components"]] == ["LAL", "✅ BOS by 6", "🤷 unsure"]
    assert [x["label"] for x in second["components"]] == ["DEN", "PHX", "🤷 unsure"]

    got = store.get_game(a.league, a.event_id)
    assert (got.pick, got.confidence, got.pick_margin, got.pick_total) == ("BOS", Confidence.CONFIDENT, 6, 224)
    assert got.pick_margin_text == "by 6" and got.pick_note == "tatum back, lakers on a b2b"


def test_unreadable_margin_saves_team_and_says_so(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    edits = []
    resp = do(
        modal_submit(g, values={"margin_text": "comfortably"}),
        store,
        edit_message=lambda ch, mid, payload: edits.append((ch, mid, payload["components"])),
    )
    assert resp["type"] == 4 and resp["data"]["flags"] == 64
    assert resp["data"]["content"] == "saved BOS but couldnt read a margin, tap BOS again to add one"
    got = store.get_game(g.league, g.event_id)
    assert got.pick == "BOS" and got.pick_margin is None and got.pick_margin_text == "comfortably"
    [(ch, mid, rows)] = edits
    assert (ch, mid) == ("dm-1", "m1")
    assert rows[0]["components"][1]["label"] == "✅ BOS"


def test_total_out_of_range_dropped_with_note(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(modal_submit(g, values={"margin_text": "6", "total_text": "24"}), store)
    assert "nba totals are 150-300" in resp["data"]["content"]
    got = store.get_game(g.league, g.event_id)
    assert got.pick_margin == 6 and got.pick_total is None and got.pick_total_text == "24"


def test_unsure_with_lean(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    values = {"lean_text": "celtics", "margin_text": "by 2", "total_text": "", "note_text": "back to back"}
    resp = do(modal_submit(g, kind="unsuremodal", values=values), store)
    assert resp["type"] == 7
    assert resp["data"]["components"][0]["components"][2]["label"] == "🤷 leaning BOS"
    got = store.get_game(g.league, g.event_id)
    assert (got.confidence, got.pick, got.pick_margin, got.lean_text) == (Confidence.UNSURE, "BOS", 2, "celtics")


def test_blank_unsure_is_valid(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(modal_submit(g, kind="unsuremodal", values={"lean_text": "", "note_text": ""}), store)
    assert resp["type"] == 7
    assert resp["data"]["components"][0]["components"][2]["label"] == "🤷 no idea"
    got = store.get_game(g.league, g.event_id)
    assert got.confidence == Confidence.UNSURE and got.pick is None and got.has_entry


def test_unclear_lean_saved_as_unsure_with_note(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    resp = do(modal_submit(g, kind="unsuremodal", values={"lean_text": "lakers or celtics"}), store)
    assert resp["data"]["content"] == "saved as unsure, couldnt tell which team u meant"
    assert store.get_game(g.league, g.event_id).pick is None


def test_switch_unsure_to_confident_replaces_everything(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    do(modal_submit(g, kind="unsuremodal", values={"lean_text": "LAL", "note_text": "coin flip", "total_text": "220"}), store)
    do(modal_submit(g, team="BOS", values={"margin_text": "5"}), store)
    got = store.get_game(g.league, g.event_id)
    assert (got.confidence, got.pick, got.pick_margin) == (Confidence.CONFIDENT, "BOS", 5)
    assert got.pick_note is None and got.pick_total is None and got.lean_text is None


def test_modal_submitted_after_tipoff_is_rejected(store):
    g = make_game(NOW + timedelta(minutes=1))
    store.upsert_games([g])
    later = NOW + timedelta(minutes=2)
    resp = route(modal_submit(g, values={"margin_text": "6"}), owner_id=OWNER, store=store, cfg=CFG, now=later)
    assert resp["data"]["content"] == "🔒 locked, game already started"
    assert store.get_game(g.league, g.event_id).pick is None


def test_modal_from_reminder_syncs_original_slate(store):
    a, b = make_game(NOW + timedelta(hours=2)), make_game(NOW + timedelta(hours=3))
    store.upsert_games([a, b])
    store.save_message_ids([SentMessage("slate-1", [a, b])])
    edits = []
    resp = do(
        modal_submit(a, values={"margin_text": "6"}, message_id="reminder-9"),
        store,
        update_slate=lambda mid, gs: edits.append((mid, gs)),
    )
    assert resp["type"] == 7
    [(mid, games)] = edits
    assert mid == "slate-1"
    assert {g.gid: g.pick for g in games} == {a.gid: "BOS", b.gid: None}


def test_modal_from_slate_does_not_double_edit(store):
    a = make_game(NOW + timedelta(hours=2))
    store.upsert_games([a])
    store.save_message_ids([SentMessage("slate-1", [a])])
    edits = []
    do(modal_submit(a, values={"margin_text": "6"}, message_id="slate-1"), store, update_slate=lambda *x: edits.append(x))
    assert edits == []


def test_discord_failures_never_lose_the_pick(store):
    a = make_game(NOW + timedelta(hours=2))
    store.upsert_games([a])
    store.save_message_ids([SentMessage("slate-1", [a])])

    def boom(*_):
        raise RuntimeError("discord down")

    resp = do(modal_submit(a, values={"margin_text": "??"}, message_id="other"), store, update_slate=boom, edit_message=boom)
    assert resp["type"] == 4
    assert store.get_game(a.league, a.event_id).pick == "BOS"


def test_modal_values_handles_label_components():
    from messaging.discord.interactions import modal_values

    data = {
        "components": [
            {"type": 18, "component": {"type": 4, "custom_id": "margin_text", "value": "by 6"}},
            {"type": 1, "components": [{"type": 4, "custom_id": "note_text", "value": ""}]},
        ]
    }
    assert modal_values(data) == {"margin_text": "by 6", "note_text": ""}


def test_stats_command(store):
    g = final(make_game(NOW - timedelta(days=1), pick="BOS"), 100, 90)
    store.upsert_games([g])
    g.result = Result.WIN
    store.save_results([g])
    resp = do({"type": 2, "user": {"id": OWNER}, "data": {"name": "stats"}}, store)
    assert resp["type"] == 4 and "flags" not in resp["data"]  # plain DM, not ephemeral
    assert "winners: 1-0 (100.0%)" in resp["data"]["content"]


def test_today_command(store):
    g = make_game(NOW + timedelta(hours=5), pick="BOS")
    later = make_game(NOW + timedelta(hours=30))  # tomorrow's slate, not today's
    store.upsert_games([g, later])
    resp = do({"type": 2, "member": {"user": {"id": OWNER}}, "data": {"name": "today"}}, store)
    from messaging.discord import cards

    text = cards.to_text(resp["data"])
    assert resp["data"]["flags"] == cards.IS_COMPONENTS_V2
    assert "✅ BOS" in text  # a pick with no margin shows in the dropdown placeholder
    assert text.count("@") == 1  # tomorrow's game isn't in today's slate


# --- Lambda handler ----------------------------------------------------------


@pytest.fixture
def lambda_env(monkeypatch, store):
    secrets = Secrets(bot_token="t", public_key=PUBLIC_HEX, app_id="a", user_id=OWNER)
    monkeypatch.setattr(handler_mod, "_deps", lambda cfg: (secrets, store, None))
    return store


def test_handler_rejects_bad_signature(lambda_env):
    body = b'{"type":1}'
    headers = sign(body)
    headers["x-signature-ed25519"] = "00" * 64
    resp = handler_mod.handler({"body": body.decode(), "headers": headers})
    assert resp["statusCode"] == 401


def test_handler_rejects_missing_signature(lambda_env):
    assert handler_mod.handler({"body": "{}", "headers": {}})["statusCode"] == 401


def test_handler_ping_with_base64_body_and_mixed_case_headers(lambda_env):
    body = b'{"type":1}'
    headers = {k.title(): v for k, v in sign(body).items()}
    event = {"body": base64.b64encode(body).decode(), "isBase64Encoded": True, "headers": headers}
    resp = handler_mod.handler(event)
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"]) == {"type": 1}


def test_handler_modal_end_to_end(lambda_env, monkeypatch):
    monkeypatch.setattr(handler_mod, "utc_now", lambda: NOW)
    g = make_game(NOW + timedelta(hours=2), league=League.NFL, home="BUF", away="KC")
    lambda_env.upsert_games([g])

    body = json.dumps(click(g, "KC")).encode()
    resp = handler_mod.handler({"body": body.decode(), "headers": sign(body)})
    assert json.loads(resp["body"])["type"] == 9

    body = json.dumps(modal_submit(g, team="KC", values={"margin_text": "a td, so 7"})).encode()
    resp = handler_mod.handler({"body": body.decode(), "headers": sign(body)})
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["type"] == 7
    got = lambda_env.get_game(League.NFL, g.event_id)
    assert got.pick == "KC" and got.pick_margin == 7


def graded_pick(store, days_ago, hs, as_, **kw):
    from core import grading

    g = final(make_game(NOW - timedelta(days=days_ago), **kw), hs, as_)
    store.upsert_games([g])
    grading.apply(g)
    store.save_results([g])
    return g


def command(name, **options):
    return {
        "type": 2,
        "user": {"id": OWNER},
        "data": {"name": name, "options": [{"name": k, "value": v} for k, v in options.items()]},
    }


def test_stats_command_with_options(store):
    graded_pick(store, 2, 110, 100, pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=6)
    graded_pick(store, 40, 100, 110, pick="BOS", confidence=Confidence.CONFIDENT)
    graded_pick(store, 2, 27, 20, league=League.NFL, home="KC", away="BUF", pick="KC", confidence=Confidence.CONFIDENT)

    week = do(command("stats", period="7d"), store)["data"]["content"]
    assert week.startswith("📈 stats · last 7 days · nba + nfl\nwinners: 2-0")
    nba_all = do(command("stats", league="NBA", period="all"), store)["data"]["content"]
    assert nba_all.startswith("📈 stats · all time · nba\nwinners: 1-1")
    default = do(command("stats"), store)["data"]["content"]
    assert default.startswith("📈 stats · season · nba + nfl")


def test_history_command(store):
    graded_pick(store, 1, 112, 104, pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=6, pick_note="tatum back")
    graded_pick(store, 2, 100, 102, pick="BOS", confidence=Confidence.CONFIDENT, pick_margin=4, pick_note="gut")
    graded_pick(store, 3, 100, 110, confidence=Confidence.UNSURE)
    graded_pick(store, 4, 100, 90)  # no pick: never in history

    text = do(command("history"), store)["data"]["content"]
    assert text.split("\n") == [
        "🗒 last 3",
        "✅ BOS by 6 · won by 8 (off by 2)",
        '   "tatum back"',
        "❌ BOS by 4 · lost by 2 (off by 6)",
        '   "gut"',
        "🤷 LAL @ BOS · skipped",
    ]
    misses = do(command("history", filter="misses"), store)["data"]["content"]
    assert misses.split("\n")[:2] == ["🗒 last 1 · misses", "❌ BOS by 4 · lost by 2 (off by 6)"]
    assert do(command("history", n=1), store)["data"]["content"].startswith("🗒 last 1\n✅ BOS by 6")
    assert do(command("history", n=500), store)["type"] == 4  # clamped, no crash
