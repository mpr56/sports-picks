"""Run a scheduled pass locally against live ESPN data and print the messages.

By default this uses an in-memory store, so nothing touches AWS or Discord.

    python scripts/dry_run.py                      # evening run, now
    python scripts/dry_run.py --run both           # evening, then the next 04:00 reminder
    python scripts/dry_run.py --now 2026-12-01T07:00:00Z
    python scripts/dry_run.py --send               # really DM the slate (needs DISCORD_* env vars)
    python scripts/dry_run.py --table picks-bot    # read/write the real DynamoDB table (grades persist;
                                                   # message ids and "reported" flags are not saved)
"""

from __future__ import annotations

import argparse
import logging
import sys
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from core.config import Config, load_secrets  # noqa: E402
from core.models import parse_iso, utc_now  # noqa: E402
from core.slate import last_run_at  # noqa: E402
from core.store import DynamoStore, MemoryStore  # noqa: E402
from handlers.scheduled import run_once  # noqa: E402
from messaging.console import ConsoleMessenger  # noqa: E402


def next_local(after: datetime, run_time, tz) -> datetime:
    return last_run_at(after, run_time, tz) + timedelta(days=1)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", choices=["evening", "morning", "both"], default="evening")
    ap.add_argument("--now", help="UTC ISO time to pretend it is (default: now)")
    ap.add_argument("--table", help="use this DynamoDB table instead of an in-memory store")
    ap.add_argument("--send", action="store_true", help="send real Discord DMs instead of printing")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(message)s")
    cfg = Config.from_env()
    now = parse_iso(args.now) if args.now else utc_now()

    if args.table:
        store = DynamoStore(args.table)
        # Real table: don't record message ids or recap flags for messages that weren't really sent.
        cfg = replace(cfg, dry_run=not args.send)
    else:
        store = MemoryStore()

    if args.send:
        from messaging.discord.client import DiscordClient
        from messaging.discord.messenger import DiscordMessenger

        secrets = load_secrets(cfg)
        messenger = DiscordMessenger(DiscordClient(secrets.bot_token), secrets.user_id, cfg.tz, list(cfg.leagues))
    else:
        messenger = ConsoleMessenger(cfg.tz, list(cfg.leagues), clock=lambda: now, out=print)

    runs = [("evening", now), ("morning", next_local(now, cfg.morning_time, cfg.tz))] if args.run == "both" else [(args.run, now)]
    for run, at in runs:
        if isinstance(messenger, ConsoleMessenger):
            messenger.clock = lambda at=at: at
        print(f"\n===== {run} run @ {at.astimezone(cfg.tz):%a %d %b %H:%M %Z} =====")
        summary = run_once(run, at, cfg, store, messenger)
        print(f"\n{summary}")


if __name__ == "__main__":
    main()
