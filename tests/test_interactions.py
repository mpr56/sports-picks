import base64
import json
from datetime import timedelta

import pytest
from nacl.signing import SigningKey

from core.config import Config, Secrets
from core.models import League, Result, SentMessage, Status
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


def test_pick_updates_message_components(store):
    a, b = make_game(NOW + timedelta(hours=2)), make_game(NOW + timedelta(hours=3), home="PHX", away="DEN")
    store.upsert_games([a, b])
    rows = render.components([a, b], NOW)
    resp = do(click(a, "BOS", rows=rows), store)
    assert resp["type"] == 7
    first, second = resp["data"]["components"]
    assert [x["style"] for x in first["components"]] == [render.STYLE_SECONDARY, render.STYLE_SUCCESS]
    assert all(x["style"] == render.STYLE_PRIMARY for x in second["components"])
    assert store.get_game(a.league, a.event_id).pick == "BOS"

    # Switch the pick.
    resp = do(click(a, "LAL", rows=rows), store)
    first = resp["data"]["components"][0]
    assert [x["style"] for x in first["components"]] == [render.STYLE_SUCCESS, render.STYLE_SECONDARY]
    assert store.get_game(a.league, a.event_id).pick == "LAL"


def test_locked_after_start(store):
    g = make_game(NOW - timedelta(minutes=1))
    store.upsert_games([g])
    resp = do(click(g, "BOS"), store)
    assert resp == {"type": 4, "data": {"content": "🔒 locked, game already started", "flags": 64}}


def test_locked_when_void(store):
    g = make_game(NOW + timedelta(hours=1), status=Status.VOID)
    store.upsert_games([g])
    assert "locked" in do(click(g, "BOS"), store)["data"]["content"]


def test_unknown_game(store):
    g = make_game()
    assert do(click(g, "BOS"), store)["data"]["content"] == "Couldn't find that game."


def test_pick_from_reminder_syncs_original_slate(store):
    a, b = make_game(NOW + timedelta(hours=2)), make_game(NOW + timedelta(hours=3))
    store.upsert_games([a, b])
    store.save_message_ids([SentMessage("slate-1", [a, b])])
    edits = []
    resp = do(click(a, "BOS", message_id="reminder-9"), store, update_slate=lambda mid, gs: edits.append((mid, gs)))
    assert resp["type"] == 7
    [(mid, games)] = edits
    assert mid == "slate-1"
    assert {g.gid: g.pick for g in games} == {a.gid: "BOS", b.gid: None}


def test_pick_from_slate_does_not_double_edit(store):
    a = make_game(NOW + timedelta(hours=2))
    store.upsert_games([a])
    store.save_message_ids([SentMessage("slate-1", [a])])
    edits = []
    do(click(a, "BOS", message_id="slate-1"), store, update_slate=lambda *x: edits.append(x))
    assert edits == []


def test_slate_sync_failure_still_saves_pick(store):
    a = make_game(NOW + timedelta(hours=2))
    store.upsert_games([a])
    store.save_message_ids([SentMessage("slate-1", [a])])

    def boom(*_):
        raise RuntimeError("discord down")

    assert do(click(a, "BOS", message_id="other"), store, update_slate=boom)["type"] == 7
    assert store.get_game(a.league, a.event_id).pick == "BOS"


def test_stats_command(store):
    g = final(make_game(NOW - timedelta(days=1), pick="BOS"), 100, 90)
    store.upsert_games([g])
    g.result = Result.WIN
    store.save_results([g])
    resp = do({"type": 2, "user": {"id": OWNER}, "data": {"name": "stats"}}, store)
    assert resp["type"] == 4
    assert "Overall: 1-0 (100.0%)" in resp["data"]["content"]


def test_today_command(store):
    g = make_game(NOW + timedelta(hours=5), pick="BOS")
    later = make_game(NOW + timedelta(hours=30))  # tomorrow's slate, not today's
    store.upsert_games([g, later])
    resp = do({"type": 2, "member": {"user": {"id": OWNER}}, "data": {"name": "today"}}, store)
    content = resp["data"]["content"]
    assert "picked BOS" in content
    assert content.count("LAL @ BOS") == 1
    assert len(resp["data"]["components"]) == 1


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


def test_handler_button_end_to_end(lambda_env, monkeypatch):
    monkeypatch.setattr(handler_mod, "utc_now", lambda: NOW)
    g = make_game(NOW + timedelta(hours=2), league=League.NFL, home="BUF", away="KC")
    lambda_env.upsert_games([g])
    body = json.dumps(click(g, "KC")).encode()
    resp = handler_mod.handler({"body": body.decode(), "headers": sign(body)})
    assert resp["statusCode"] == 200
    assert json.loads(resp["body"])["type"] == 7
    assert lambda_env.get_game(League.NFL, g.event_id).pick == "KC"
