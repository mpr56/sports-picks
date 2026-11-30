"""Discord interaction plumbing: signature check, parsing, response shapes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from messaging.discord.render import FLAG_EPHEMERAL

PING, APPLICATION_COMMAND, MESSAGE_COMPONENT, MODAL_SUBMIT = 1, 2, 3, 5
PONG, CHANNEL_MESSAGE, UPDATE_MESSAGE, MODAL = 1, 4, 7, 9


def verify_signature(public_key_hex: str, signature_hex: str, timestamp: str, body: bytes) -> bool:
    try:
        VerifyKey(bytes.fromhex(public_key_hex)).verify(timestamp.encode() + body, bytes.fromhex(signature_hex))
        return True
    except (BadSignatureError, ValueError, TypeError):
        return False


def user_id_of(interaction: dict[str, Any]) -> str | None:
    """DMs put the user at top level; guild interactions nest it under member."""
    user = interaction.get("user") or (interaction.get("member") or {}).get("user") or {}
    return user.get("id")


@dataclass(frozen=True)
class GameAction:
    """A button click or modal submit aimed at one game."""

    # v2: "pick" | "unsure" (buttons), "pickmodal" | "unsuremodal" (modals)
    # v3: "pickselect" (dropdown), "note" (button), "notemodal" (modal)
    kind: str
    league: str
    event_id: str
    team: str | None = None


_SHAPES = {"pick": 4, "unsure": 3, "pickmodal": 4, "unsuremodal": 3, "pickselect": 3, "note": 3, "notemodal": 3}


def parse_action(custom_id: str) -> GameAction | None:
    parts = custom_id.split(":")
    if not parts or _SHAPES.get(parts[0]) != len(parts) or not all(parts[1:]):
        return None
    return GameAction(kind=parts[0], league=parts[1], event_id=parts[2], team=parts[3] if len(parts) == 4 else None)


def parse_pick(custom_id: str) -> GameAction | None:
    """v1 name, kept for the team-button shape only."""
    action = parse_action(custom_id)
    return action if action and action.kind == "pick" else None


def modal_values(data: dict[str, Any]) -> dict[str, str]:
    """custom_id -> submitted text. Handles both legacy action-row modals and
    the newer Label-wrapped components."""
    out: dict[str, str] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if node.get("type") == 4 and "custom_id" in node:
                out[node["custom_id"]] = node.get("value") or ""
            for key in ("components", "component"):
                if key in node:
                    walk(node[key])
        elif isinstance(node, list):
            for child in node:
                walk(child)

    walk(data.get("components", []))
    return out


def select_value(data: dict[str, Any]) -> str | None:
    values = data.get("values") or []
    return values[0] if values else None


def command_options(data: dict[str, Any]) -> dict[str, Any]:
    return {o["name"]: o.get("value") for o in data.get("options", []) or []}


def pong() -> dict[str, Any]:
    return {"type": PONG}


def ephemeral(text: str) -> dict[str, Any]:
    return {"type": CHANNEL_MESSAGE, "data": {"content": text, "flags": FLAG_EPHEMERAL}}


def message(payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": CHANNEL_MESSAGE, "data": payload}


def modal(payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": MODAL, "data": payload}


def update_components(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": UPDATE_MESSAGE, "data": {"components": rows}}


def update_message(payload: dict[str, Any]) -> dict[str, Any]:
    """Replace the whole message the interaction came from (cards)."""
    return {"type": UPDATE_MESSAGE, "data": payload}
