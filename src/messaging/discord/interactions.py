"""Discord interaction plumbing: signature check, parsing, response shapes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nacl.exceptions import BadSignatureError
from nacl.signing import VerifyKey

from messaging.discord.render import FLAG_EPHEMERAL

PING, APPLICATION_COMMAND, MESSAGE_COMPONENT = 1, 2, 3
PONG, CHANNEL_MESSAGE, UPDATE_MESSAGE = 1, 4, 7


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
class PickClick:
    league: str
    event_id: str
    team: str


def parse_pick(custom_id: str) -> PickClick | None:
    parts = custom_id.split(":")
    if len(parts) != 4 or parts[0] != "pick" or not all(parts[1:]):
        return None
    return PickClick(league=parts[1], event_id=parts[2], team=parts[3])


def pong() -> dict[str, Any]:
    return {"type": PONG}


def ephemeral(text: str) -> dict[str, Any]:
    return {"type": CHANNEL_MESSAGE, "data": {"content": text, "flags": FLAG_EPHEMERAL}}


def message(payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": CHANNEL_MESSAGE, "data": payload}


def update_components(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"type": UPDATE_MESSAGE, "data": {"components": rows}}
