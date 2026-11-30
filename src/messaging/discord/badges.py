"""Team badge emoji (application emoji uploaded by scripts/make_badges.py).

badges.json maps league -> team -> emoji id. Anything missing renders as the
plain abbreviation, so the bot works before (or without) the upload.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

BADGES_FILE = Path(__file__).with_name("badges.json")


def emoji_name(league: str, team: str) -> str:
    return f"{league}_{team}".lower()


@lru_cache(maxsize=1)
def _load() -> dict[str, dict[str, str]]:
    try:
        return json.loads(BADGES_FILE.read_text())
    except (OSError, ValueError):
        return {}


def emoji(league: str, team: str) -> dict[str, Any] | None:
    """Partial emoji object for select options and buttons, or None."""
    eid = _load().get(str(league), {}).get(team)
    return {"id": eid, "name": emoji_name(league, team)} if eid else None


def inline(league: str, team: str) -> str:
    """Emoji markdown for message text ("<:nba_bos:123> "), or "" if there's no badge."""
    e = emoji(league, team)
    return f"<:{e['name']}:{e['id']}> " if e else ""
