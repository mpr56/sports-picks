"""Lambda entry for Discord interactions (Function URL)."""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import datetime
from typing import Any, Callable

from core import stats
from core.config import Config, cached_secrets
from core.models import utc_now
from core.slate import today_window
from core.store import BaseStore, DynamoStore, GameNotFound, InvalidTeam, PickLocked, gid_of
from messaging.discord import interactions as ix
from messaging.discord import render

log = logging.getLogger()
log.setLevel(logging.INFO)

BOT_DM_CONTEXT = 1
SLATE_EDIT_TIMEOUT = 1.5  # seconds; Discord wants our reply within 3s overall


def handle_pick(
    interaction: dict[str, Any],
    store: BaseStore,
    cfg: Config,
    now: datetime,
    update_slate: Callable[[str, list], None] | None,
) -> dict[str, Any]:
    click = ix.parse_pick(interaction.get("data", {}).get("custom_id", ""))
    if click is None:
        return ix.ephemeral("Unknown button.")
    try:
        game = store.save_pick(click.league, click.event_id, click.team, now)
    except PickLocked:
        return ix.ephemeral("🔒 locked, game already started")
    except (GameNotFound, InvalidTeam):
        return ix.ephemeral("Couldn't find that game.")

    # Re-render every row of the clicked message. The index is eventually
    # consistent, so splice in the game we just wrote rather than re-reading it.
    msg = interaction.get("message") or {}
    keys = render.game_ids_in_components(msg.get("components", []))
    by_gid = {g.gid: g for g in store.get_games(gid_of(lg, ev) for lg, ev in keys)}
    by_gid[game.gid] = game
    rows = [by_gid[gid_of(lg, ev)] for lg, ev in keys if gid_of(lg, ev) in by_gid] or [game]

    # Picked from a reminder or /today: keep the original slate message in sync.
    if update_slate and game.discord_message_id and game.discord_message_id != msg.get("id"):
        try:
            siblings = {g.gid: g for g in store.games_for_message(game.discord_message_id, game.start_time)}
            siblings[game.gid] = game
            update_slate(game.discord_message_id, list(siblings.values()))
        except Exception:  # noqa: BLE001 - best effort; the pick is already saved
            log.exception("could not update slate message %s", game.discord_message_id)

    return ix.update_components(render.components(rows, now))


def handle_command(interaction: dict[str, Any], store: BaseStore, cfg: Config, now: datetime) -> dict[str, Any]:
    name = interaction.get("data", {}).get("name")
    if name == "stats":
        s = stats.compute(store.all_graded(), now, list(cfg.leagues))
        return ix.message({"content": render.stats_text(s)})
    if name == "today":
        start, end = today_window(now, cfg.evening_time, cfg.tz, cfg.slate_hours)
        games = store.games_between(start, end)
        return ix.message(render.today_message(games, cfg.tz, now, start.date()))
    return ix.ephemeral(f"Unknown command: {name}")


def route(
    interaction: dict[str, Any],
    *,
    owner_id: str,
    store: BaseStore,
    cfg: Config,
    now: datetime,
    update_slate: Callable[[str, list], None] | None = None,
) -> dict[str, Any]:
    kind = interaction.get("type")
    if kind == ix.PING:
        return ix.pong()
    if ix.user_id_of(interaction) != owner_id:
        return ix.ephemeral("This bot only takes picks from its owner.")
    if kind == ix.MESSAGE_COMPONENT:
        return handle_pick(interaction, store, cfg, now, update_slate)
    if kind == ix.APPLICATION_COMMAND:
        return handle_command(interaction, store, cfg, now)
    return ix.ephemeral("Unsupported interaction.")


# --- Lambda wiring ----------------------------------------------------------

_store: DynamoStore | None = None
_messenger: Any = None


def _deps(cfg: Config):
    global _store, _messenger
    secrets = cached_secrets()
    if _store is None:
        _store = DynamoStore(cfg.table_name)
    if _messenger is None:
        from messaging.discord.client import DiscordClient
        from messaging.discord.messenger import DiscordMessenger

        _messenger = DiscordMessenger(DiscordClient(secrets.bot_token), secrets.user_id, cfg.tz, list(cfg.leagues))
    return secrets, _store, _messenger


def _raw_body(event: dict[str, Any]) -> bytes:
    body = event.get("body") or ""
    return base64.b64decode(body) if event.get("isBase64Encoded") else body.encode()


def _respond(status: int, body: Any) -> dict[str, Any]:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body) if not isinstance(body, str) else body,
    }


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    cfg = Config.from_env()
    secrets, store, messenger = _deps(cfg)

    raw = _raw_body(event)
    headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
    sig, ts = headers.get("x-signature-ed25519"), headers.get("x-signature-timestamp")
    if not sig or not ts or not ix.verify_signature(secrets.public_key, sig, ts, raw):
        return _respond(401, "invalid request signature")

    interaction = json.loads(raw)

    # Clicks in the bot DM tell us the DM channel for free; skip the lookup call.
    channel_id = interaction.get("channel_id") or (interaction.get("channel") or {}).get("id")
    if interaction.get("context") == BOT_DM_CONTEXT and channel_id:
        from messaging.discord import client as discord_client

        discord_client._dm_channel_cache.setdefault(secrets.user_id, channel_id)

    def update_slate(message_id: str, games: list) -> None:
        messenger.update_slate_message(message_id, games, timeout=SLATE_EDIT_TIMEOUT)

    resp = route(
        interaction,
        owner_id=secrets.user_id,
        store=store,
        cfg=cfg,
        now=utc_now(),
        update_slate=update_slate,
    )
    return _respond(200, resp)


# Cold starts: Discord allows 3s per interaction. Loading boto3, fetching the
# SSM secrets and building clients took ~2.3s inside the first request, so do
# it during Lambda's init phase instead. Off-Lambda (tests, scripts) this is skipped.
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    try:
        _deps(Config.from_env())
    except Exception:  # noqa: BLE001 - the first request will retry and surface the error
        log.exception("eager init failed; retrying on first request")
