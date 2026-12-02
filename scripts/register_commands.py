"""Register the /stats, /history, /today and /injuries slash commands with Discord.

Reads DISCORD_BOT_TOKEN and DISCORD_APP_ID from env vars, falling back to SSM
(SSM_PREFIX, default /picks-bot). Safe to re-run: it overwrites the global
command list.

    python scripts/register_commands.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.config import Config, load_secrets  # noqa: E402
from messaging.discord.client import DiscordClient  # noqa: E402

GUILD_INSTALL = 0
CONTEXT_GUILD, CONTEXT_BOT_DM = 0, 1

STRING, INTEGER = 3, 4


def choices(*values: str) -> list[dict[str, str]]:
    return [{"name": v.lower(), "value": v} for v in values]


COMMANDS = [
    {
        "name": "stats",
        "type": 1,
        "description": "Winner record, unsure leans, margin + total accuracy",
        "integration_types": [GUILD_INSTALL],
        "contexts": [CONTEXT_GUILD, CONTEXT_BOT_DM],
        "options": [
            {"type": STRING, "name": "league", "description": "nba, nfl or all (default all)",
             "required": False, "choices": choices("NBA", "NFL", "all")},
            {"type": STRING, "name": "period", "description": "default season",
             "required": False, "choices": choices("7d", "30d", "season", "all")},
        ],
    },
    {
        "name": "history",
        "type": 1,
        "description": "Recent graded picks with your notes",
        "integration_types": [GUILD_INSTALL],
        "contexts": [CONTEXT_GUILD, CONTEXT_BOT_DM],
        "options": [
            {"type": INTEGER, "name": "n", "description": "how many (default 10)",
             "required": False, "min_value": 1, "max_value": 25},
            {"type": STRING, "name": "filter", "description": "all, misses or unsure (default all)",
             "required": False, "choices": choices("all", "misses", "unsure")},
        ],
    },
    {
        "name": "today",
        "type": 1,
        "description": "The current slate with your picks so far",
        "integration_types": [GUILD_INSTALL],
        "contexts": [CONTEXT_GUILD, CONTEXT_BOT_DM],
    },
    {
        "name": "injuries",
        "type": 1,
        "description": "ESPN injury report for today's NBA games",
        "integration_types": [GUILD_INSTALL],
        "contexts": [CONTEXT_GUILD, CONTEXT_BOT_DM],
    },
]


def main() -> None:
    secrets = load_secrets(Config.from_env())
    result = DiscordClient(secrets.bot_token).overwrite_global_commands(secrets.app_id, COMMANDS)
    for cmd in result:
        print(f"registered /{cmd['name']} ({cmd['id']})")


if __name__ == "__main__":
    main()
