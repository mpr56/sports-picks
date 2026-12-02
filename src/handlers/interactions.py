"""Lambda entry for Discord interactions (Function URL).

Flow for a pick (v3 cards):
  dropdown (type 3, select)  -> re-check lock, save team + range, reply UPDATE_MESSAGE (type 7)
  Note button (type 3)       -> reply with the details modal (type 9)
  details submit (type 5)    -> re-check lock, parse, save, reply UPDATE_MESSAGE (type 7)

v2 messages (team / 🤷 buttons -> modal) still work, so slates sent before an
upgrade keep taking picks.

NBA cards also carry an 🩹 Injuries button (and there's /injuries): it fetches
ESPN's injury list right then and replies with a report for that day's games.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from datetime import datetime, time, timedelta
from typing import Any, Callable

from core import stats
from core.config import Config, cached_secrets
from core.injuries import Fetcher, http_fetcher, parse_injuries
from core.models import Confidence, Game, League, PickEntry, utc_now
from core.parse import TOTAL_RANGE, parse_margin, parse_total, range_by_index, range_for
from core.slate import today_window
from core.store import BaseStore, DynamoStore, GameNotFound, InvalidTeam, PickLocked, gid_of
from core.teams import match_lean
from messaging.discord import cards
from messaging.discord import interactions as ix
from messaging.discord import render

log = logging.getLogger()
log.setLevel(logging.INFO)

BOT_DM_CONTEXT = 1
DISCORD_EDIT_TIMEOUT = 1.5  # seconds; Discord wants our reply within 3s overall

LOCKED = "🔒 locked, game already started"
NOT_FOUND = "Couldn't find that game."
HISTORY_DEFAULT, HISTORY_MAX = 10, 25

UpdateSlate = Callable[[str, list[Game]], None]
EditMessage = Callable[[str, str, dict[str, Any]], None]  # channel, message id, payload


# --- buttons: open a modal ---------------------------------------------------


def handle_button(interaction: dict[str, Any], store: BaseStore, now: datetime) -> dict[str, Any]:
    action = ix.parse_action(interaction.get("data", {}).get("custom_id", ""))
    if action is None or action.kind not in ("pick", "unsure"):
        return ix.ephemeral("Unknown button.")
    game = store.get_game(action.league, action.event_id)
    if game is None or (action.team is not None and action.team not in game.teams()):
        return ix.ephemeral(NOT_FOUND)
    if game.is_locked(now):
        return ix.ephemeral(LOCKED)
    if action.kind == "pick":
        return ix.modal(render.pick_modal(game, action.team))
    return ix.modal(render.unsure_modal(game))


# --- modal submit: parse + save ----------------------------------------------


def total_note(problem: str, game: Game) -> str:
    if problem == "out_of_range":
        lo, hi = TOTAL_RANGE[game.league]
        return f"couldnt use that total ({str(game.league).lower()} totals are {lo}-{hi}), saved the rest"
    return "couldnt read that total, saved the rest"


def build_entry(kind: str, game: Game, team: str | None, values: dict[str, str]) -> tuple[PickEntry, list[str]]:
    """Turn modal text into a PickEntry plus any notes to show the user."""
    notes: list[str] = []
    margin = parse_margin(values.get("margin_text"), game.league)
    total = parse_total(values.get("total_text"), game.league)

    if kind == "pickmodal":
        confidence = Confidence.CONFIDENT
        if margin.problem:
            notes.append(f"saved {team} but couldnt read a margin, tap {team} again to add one")
    else:
        confidence = Confidence.UNSURE
        lean_text = values.get("lean_text", "")
        team = match_lean(lean_text, game)
        if lean_text.strip() and team is None:
            notes.append("saved as unsure, couldnt tell which team u meant")
        if margin.problem:
            notes.append("couldnt read that margin, saved the rest")

    if total.problem:
        notes.append(total_note(total.problem, game))

    entry = PickEntry(
        confidence=confidence,
        team=team,
        margin=margin.value,
        margin_text=values.get("margin_text"),
        total=total.value,
        total_text=values.get("total_text"),
        note=values.get("note_text"),
        lean_text=values.get("lean_text") if kind == "unsuremodal" else None,
    )
    return entry, notes


def rerender_rows(interaction: dict[str, Any], store: BaseStore, saved: Game, now: datetime) -> list[dict[str, Any]]:
    """Every game row of the message the interaction came from, with fresh state.
    The index is eventually consistent, so splice in the game we just wrote."""
    msg = interaction.get("message") or {}
    keys = render.game_ids_in_components(msg.get("components", []))
    by_gid = {g.gid: g for g in store.get_games(gid_of(lg, ev) for lg, ev in keys)}
    by_gid[saved.gid] = saved
    games = [by_gid[gid_of(lg, ev)] for lg, ev in keys if gid_of(lg, ev) in by_gid] or [saved]
    return render.components(games, now)


def sync_slate(interaction: dict[str, Any], store: BaseStore, saved: Game, update_slate: UpdateSlate | None) -> None:
    """Picked from a reminder or /today: keep the original slate message in sync."""
    msg_id = (interaction.get("message") or {}).get("id")
    if not update_slate or not saved.discord_message_id or saved.discord_message_id == msg_id:
        return
    try:
        siblings = {g.gid: g for g in store.games_for_message(saved.discord_message_id, saved.start_time)}
        siblings[saved.gid] = saved
        update_slate(saved.discord_message_id, list(siblings.values()))
    except Exception:  # noqa: BLE001 - best effort; the pick is already saved
        log.exception("could not update slate message %s", saved.discord_message_id)


def handle_modal(
    interaction: dict[str, Any],
    store: BaseStore,
    now: datetime,
    update_slate: UpdateSlate | None = None,
    edit_message: EditMessage | None = None,
) -> dict[str, Any]:
    data = interaction.get("data", {})
    action = ix.parse_action(data.get("custom_id", ""))
    if action is None or action.kind not in ("pickmodal", "unsuremodal"):
        return ix.ephemeral("Unknown form.")
    game = store.get_game(action.league, action.event_id)
    if game is None:
        return ix.ephemeral(NOT_FOUND)
    # The modal may have been opened before tip-off and submitted after.
    if game.is_locked(now):
        return ix.ephemeral(LOCKED)

    entry, notes = build_entry(action.kind, game, action.team, ix.modal_values(data))
    try:
        saved = store.save_pick(game.league, game.event_id, entry, now)
    except PickLocked:
        return ix.ephemeral(LOCKED)
    except (GameNotFound, InvalidTeam):
        return ix.ephemeral(NOT_FOUND)

    rows = rerender_rows(interaction, store, saved, now)
    sync_slate(interaction, store, saved, update_slate)

    if not notes:
        return ix.update_components(rows)

    # One response can't both edit the message and show a private note, so
    # edit the message over REST (best effort) and reply with the note.
    msg = interaction.get("message") or {}
    channel_id = interaction.get("channel_id") or msg.get("channel_id")
    if edit_message and channel_id and msg.get("id"):
        try:
            edit_message(channel_id, msg["id"], {"components": rows})
        except Exception:  # noqa: BLE001
            log.exception("could not edit message %s", msg.get("id"))
    return ix.ephemeral("\n".join(notes))


# --- v3 cards: dropdown + Note ---------------------------------------------------


def select_fields(value: str | None, game: Game, now: datetime) -> dict[str, Any] | None:
    """What a dropdown choice writes. Team, confidence and margin only: the
    note and total survive a change of mind."""
    parts = (value or "").split(":")
    if len(parts) == 3 and parts[0] == "t" and parts[2].isdigit():
        team, r = parts[1], range_by_index(game.league, int(parts[2]))
        if team not in game.teams() or r is None:
            return None
        confidence, margin, margin_text = Confidence.CONFIDENT, r.mid, r.label
    elif len(parts) == 2 and parts[0] == "u":
        team = None if parts[1] == "-" else parts[1]
        if team is not None and team not in game.teams():
            return None
        confidence, margin, margin_text = Confidence.UNSURE, None, None
    else:
        return None
    return {
        "pick": team,
        "confidence": confidence,
        "pick_margin": margin,
        "pick_margin_text": margin_text,
        "lean_text": None,
        "picked_at": now,
    }


def note_fields(game: Game, values: dict[str, str]) -> tuple[dict[str, Any], list[str]]:
    """What the details modal writes, plus notes to show. Leaves the team and
    confidence alone."""
    notes: list[str] = []
    note = (values.get("note_text") or "").strip()
    fields: dict[str, Any] = {"pick_note": note or None}

    total_text = (values.get("total_text") or "").strip()
    total = parse_total(total_text, game.league)
    if total.problem:
        notes.append(total_note(total.problem, game))
    else:
        fields["pick_total"], fields["pick_total_text"] = total.value, total_text or None

    margin_text = (values.get("margin_text") or "").strip()
    if not margin_text:
        if cards.is_exact(game):  # cleared the exact margin: back to its range
            r = range_for(game.pick_margin, game.league)
            fields["pick_margin"], fields["pick_margin_text"] = (r.mid, r.label) if r else (None, None)
    elif not game.pick:
        notes.append("pick a team first to set a margin, saved the rest")
    else:
        margin = parse_margin(margin_text, game.league)
        if margin.problem:
            notes.append("couldnt read that margin, saved the rest")
        else:
            fields["pick_margin"], fields["pick_margin_text"] = margin.value, margin_text
    return fields, notes


def card_payload(interaction: dict[str, Any], store: BaseStore, saved: Game, tz: Any, now: datetime) -> dict[str, Any]:
    """The card message the interaction came from, rebuilt with fresh state.
    The index is eventually consistent, so splice in the game we just wrote."""
    layout = cards.parse_layout((interaction.get("message") or {}).get("components", []))
    by_gid = {g.gid: g for g in store.get_games(i.gid for i in cards.game_items(layout))}
    by_gid[saved.gid] = saved
    return cards.build(layout, by_gid.values(), tz, now)


def _card_game(interaction: dict[str, Any], kind: str, store: BaseStore, now: datetime) -> Game | dict[str, Any]:
    """The game a card interaction is for, or the error response to send."""
    action = ix.parse_action(interaction.get("data", {}).get("custom_id", ""))
    if action is None or action.kind != kind:
        return ix.ephemeral("Unknown action.")
    game = store.get_game(action.league, action.event_id)
    if game is None:
        return ix.ephemeral(NOT_FOUND)
    if game.is_locked(now):
        return ix.ephemeral(LOCKED)
    return game


def _save(store: BaseStore, game: Game, fields: dict[str, Any], now: datetime) -> Game | dict[str, Any]:
    try:
        return store.update_pick(game.league, game.event_id, fields, now)
    except PickLocked:
        return ix.ephemeral(LOCKED)
    except (GameNotFound, InvalidTeam):
        return ix.ephemeral(NOT_FOUND)


def handle_select(
    interaction: dict[str, Any], store: BaseStore, cfg: Config, now: datetime, update_slate: UpdateSlate | None = None
) -> dict[str, Any]:
    game = _card_game(interaction, "pickselect", store, now)
    if not isinstance(game, Game):
        return game
    fields = select_fields(ix.select_value(interaction.get("data", {})), game, now)
    if fields is None:
        return ix.ephemeral("Unknown option.")
    saved = _save(store, game, fields, now)
    if not isinstance(saved, Game):
        return saved
    payload = card_payload(interaction, store, saved, cfg.tz, now)
    sync_slate(interaction, store, saved, update_slate)
    return ix.update_message(payload)


def handle_note_button(interaction: dict[str, Any], store: BaseStore, now: datetime) -> dict[str, Any]:
    game = _card_game(interaction, "note", store, now)
    return ix.modal(cards.note_modal(game)) if isinstance(game, Game) else game


def handle_note_modal(
    interaction: dict[str, Any],
    store: BaseStore,
    cfg: Config,
    now: datetime,
    update_slate: UpdateSlate | None = None,
    edit_message: EditMessage | None = None,
) -> dict[str, Any]:
    # The modal may have been opened before tip-off and submitted after.
    game = _card_game(interaction, "notemodal", store, now)
    if not isinstance(game, Game):
        return game
    fields, notes = note_fields(game, ix.modal_values(interaction.get("data", {})))
    saved = _save(store, game, fields, now)
    if not isinstance(saved, Game):
        return saved
    payload = card_payload(interaction, store, saved, cfg.tz, now)
    sync_slate(interaction, store, saved, update_slate)
    if not notes:
        return ix.update_message(payload)

    # One response can't both edit the message and show a private note.
    msg = interaction.get("message") or {}
    channel_id = interaction.get("channel_id") or msg.get("channel_id")
    if edit_message and channel_id and msg.get("id"):
        try:
            edit_message(channel_id, msg["id"], payload)
        except Exception:  # noqa: BLE001
            log.exception("could not edit message %s", msg.get("id"))
    return ix.ephemeral("\n".join(notes))


# --- injuries --------------------------------------------------------------------

INJURY_TIMEOUT = 2.0  # seconds for the ESPN call; Discord wants the reply within 3s
ESPN_DOWN = "couldnt get the injury list from ESPN, try again in a sec"


def injuries_reply(games: list[Game], cfg: Config, now: datetime, fetch: Fetcher | None) -> dict[str, Any]:
    nba = [g for g in games if g.league == League.NBA]
    if fetch is None:
        return ix.ephemeral(ESPN_DOWN)
    try:
        report = parse_injuries(fetch())
    except Exception:  # noqa: BLE001 - timeouts, HTTP errors, odd JSON
        log.exception("injuries fetch failed")
        return ix.ephemeral(ESPN_DOWN)
    return ix.message(cards.injuries_message(nba, report, cfg.tz, now))


def nba_games_on(day_text: str, store: BaseStore, cfg: Config) -> list[Game] | None:
    """NBA games starting on a local date ("20261201"), or None if it isn't one."""
    try:
        day = datetime.strptime(day_text, "%Y%m%d").date()
    except ValueError:
        return None
    start = datetime.combine(day, time(0), tzinfo=cfg.tz)
    return [g for g in store.games_between(start, start + timedelta(days=1)) if g.league == League.NBA]


def handle_injuries_button(
    interaction: dict[str, Any], store: BaseStore, cfg: Config, now: datetime, fetch: Fetcher | None
) -> dict[str, Any]:
    parts = str(interaction.get("data", {}).get("custom_id", "")).split(":")
    games = nba_games_on(parts[2], store, cfg) if len(parts) == 3 and parts[1] == League.NBA else None
    if games is None:
        return ix.ephemeral("Unknown button.")
    return injuries_reply(games, cfg, now, fetch)


# --- slash commands ----------------------------------------------------------


def handle_command(
    interaction: dict[str, Any], store: BaseStore, cfg: Config, now: datetime, fetch_injuries: Fetcher | None = None
) -> dict[str, Any]:
    data = interaction.get("data", {})
    name, opts = data.get("name"), ix.command_options(data)
    if name == "stats":
        league_opt = str(opts.get("league") or "all").upper()
        league = League(league_opt) if league_opt in League.__members__ else None
        period = opts.get("period") if opts.get("period") in stats.PERIODS else "season"
        s = stats.summarize(store.all_graded(), now, league=league, period=period, leagues=list(cfg.leagues))
        return ix.message({"content": render.summary_text(s, list(cfg.leagues))})
    if name == "history":
        n = max(1, min(int(opts.get("n") or HISTORY_DEFAULT), HISTORY_MAX))
        flt = opts.get("filter") if opts.get("filter") in stats.HISTORY_FILTERS else "all"
        games = stats.history(store.all_graded(), n, flt)
        return ix.message({"content": render.history_text(games, flt)})
    if name == "today":
        start, end = today_window(now, cfg.evening_time, cfg.tz, cfg.slate_hours)
        games = store.games_between(start, end)
        return ix.message(cards.today_message(games, cfg.tz, now, start.date()))
    if name == "injuries":
        start, end = today_window(now, cfg.evening_time, cfg.tz, cfg.slate_hours)
        return injuries_reply(store.games_between(start, end), cfg, now, fetch_injuries)
    return ix.ephemeral(f"Unknown command: {name}")


def route(
    interaction: dict[str, Any],
    *,
    owner_id: str,
    store: BaseStore,
    cfg: Config,
    now: datetime,
    update_slate: UpdateSlate | None = None,
    edit_message: EditMessage | None = None,
    fetch_injuries: Fetcher | None = None,
) -> dict[str, Any]:
    kind = interaction.get("type")
    if kind == ix.PING:
        return ix.pong()
    if ix.user_id_of(interaction) != owner_id:
        return ix.ephemeral("This bot only takes picks from its owner.")
    custom_id = str(interaction.get("data", {}).get("custom_id", ""))
    prefix = custom_id.split(":", 1)[0]
    if kind == ix.MESSAGE_COMPONENT:
        if prefix == "pickselect":
            return handle_select(interaction, store, cfg, now, update_slate)
        if prefix == "note":
            return handle_note_button(interaction, store, now)
        if prefix == "injuries":
            return handle_injuries_button(interaction, store, cfg, now, fetch_injuries)
        return handle_button(interaction, store, now)
    if kind == ix.MODAL_SUBMIT:
        if prefix == "notemodal":
            return handle_note_modal(interaction, store, cfg, now, update_slate, edit_message)
        return handle_modal(interaction, store, now, update_slate, edit_message)
    if kind == ix.APPLICATION_COMMAND:
        return handle_command(interaction, store, cfg, now, fetch_injuries)
    return ix.ephemeral("Unsupported interaction.")


# --- Lambda wiring ----------------------------------------------------------

_store: DynamoStore | None = None
_messenger: Any = None
_fetch_injuries: Fetcher | None = None


def _deps(cfg: Config):
    global _store, _messenger, _fetch_injuries
    secrets = cached_secrets()
    if _store is None:
        _store = DynamoStore(cfg.table_name)
    if _messenger is None:
        from messaging.discord.client import DiscordClient
        from messaging.discord.messenger import DiscordMessenger

        _messenger = DiscordMessenger(DiscordClient(secrets.bot_token), secrets.user_id, cfg.tz, list(cfg.leagues))
    if _fetch_injuries is None:
        _fetch_injuries = http_fetcher(timeout=INJURY_TIMEOUT)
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

    def update_slate(message_id: str, games: list[Game]) -> None:
        messenger.update_slate_message(message_id, games, timeout=DISCORD_EDIT_TIMEOUT)

    def edit_message(channel: str, message_id: str, payload: dict[str, Any]) -> None:
        messenger.client.edit_message(channel, message_id, payload, timeout=DISCORD_EDIT_TIMEOUT)

    resp = route(
        interaction,
        owner_id=secrets.user_id,
        store=store,
        cfg=cfg,
        now=utc_now(),
        update_slate=update_slate,
        edit_message=edit_message,
        fetch_injuries=_fetch_injuries,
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
