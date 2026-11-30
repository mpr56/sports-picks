"""Spike: send one hand-built Components V2 game card to the owner's DM, then
edit it the way a pick would. Confirms Discord accepts the payload shapes
(container, section + button accessory, string select, separators, V2 flag on
edits) before the real card builder depends on them.

The card's dropdown and Note button aren't wired to anything; clicking them
does nothing useful until v3 is deployed.

    python scripts/spike_v2_card.py            # send + edit, print the results
    python scripts/spike_v2_card.py --delete   # also delete the card afterwards
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.config import Config, load_secrets  # noqa: E402
from messaging.discord.client import DiscordClient, DiscordError  # noqa: E402

IS_COMPONENTS_V2 = 1 << 15


def options(picked: str | None) -> list[dict]:
    out = []
    for team in ("DEN", "DET"):
        for i, label in enumerate(("1–3", "4–6", "7–10", "11+"), 1):
            value = f"t:{team}:{i}"
            out.append({"label": f"{team} by {label}", "value": value, "default": value == picked})
    for team in ("DEN", "DET"):
        out.append({"label": f"Not sure, lean {team}", "value": f"u:{team}", "emoji": {"name": "🤷"}})
    out.append({"label": "No idea, skip", "value": "u:-", "emoji": {"name": "🤷"}})
    return out


def card(picked: str | None) -> dict:
    return {
        "flags": IS_COMPONENTS_V2,
        "components": [
            {
                "type": 17,
                "accent_color": 0xE8713C,
                "components": [
                    {"type": 10, "content": "### 🏀 NBA · spike test card\n-# ignore me, the dropdown isn't wired up yet"},
                    {"type": 14, "divider": True, "spacing": 1},
                    {
                        "type": 9,
                        "components": [{"type": 10, "content": "**DEN** @ **DET** · 11:00am"}],
                        "accessory": {"type": 2, "style": 2, "label": "Note", "emoji": {"name": "📝"},
                                      "custom_id": "spike:note"},
                    },
                    {
                        "type": 1,
                        "components": [{
                            "type": 3,
                            "custom_id": "spike:select",
                            "placeholder": "Pick winner + margin",
                            "options": options(picked),
                        }],
                    },
                ],
            }
        ],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--delete", action="store_true")
    args = ap.parse_args()

    secrets = load_secrets(Config.from_env())
    client = DiscordClient(secrets.bot_token)
    channel = client.dm_channel_id(secrets.user_id)

    try:
        sent = client.send_message(channel, card(None))
    except DiscordError as exc:
        sys.exit(f"send failed: {exc}")
    print(f"sent {sent['id']} flags={sent.get('flags')}")

    try:
        edited = client.edit_message(channel, sent["id"], card("t:DET:2"))
        print(f"edit with V2 flag ok, flags={edited.get('flags')}")
    except DiscordError as exc:
        print(f"edit with V2 flag failed: {exc}")

    no_flag = card("t:DET:1")
    del no_flag["flags"]
    try:
        client.edit_message(channel, sent["id"], no_flag)
        print("edit without flag ok")
    except DiscordError as exc:
        print(f"edit without flag failed: {exc}")

    print(json.dumps(sent["components"], indent=1)[:1500])

    if args.delete:
        client.http.delete(f"/channels/{channel}/messages/{sent['id']}")
        print("deleted")


if __name__ == "__main__":
    main()
