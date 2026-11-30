"""Lambda entry for the 04:00 (morning) and 18:00 (evening) runs."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from core import fixtures, grading, slate, stats
from core.config import Config, cached_secrets
from core.models import parse_iso, utc_now
from core.store import BaseStore, DynamoStore
from messaging.base import Messenger

log = logging.getLogger()
log.setLevel(logging.INFO)

EVENING, MORNING = "evening", "morning"
RESULTS_LOOKBACK = timedelta(days=7)


@dataclass
class RunSummary:
    run: str
    fetched: int = 0
    graded: int = 0
    results_sent: int = 0
    slate_sent: int = 0
    reminded: int = 0
    errors: list[str] = field(default_factory=list)


def run_once(
    run: str,
    now: datetime,
    cfg: Config,
    store: BaseStore,
    messenger: Messenger,
    getter: fixtures.Getter | None = None,
) -> RunSummary:
    if run not in (EVENING, MORNING):
        raise ValueError(f"unknown run {run!r}")
    persist = not cfg.dry_run  # dry runs must not mark anything as sent
    summary = RunSummary(run=run)
    start = now - timedelta(hours=cfg.lookback_hours)
    end = now + timedelta(hours=cfg.slate_hours)

    # 1. Refresh fixtures.
    fetched = fixtures.fetch_window(start, end, list(cfg.leagues), getter)
    summary.fetched, summary.errors = len(fetched.games), fetched.errors
    if fetched.errors:
        messenger.send_alert("⚠️ fixtures fetch failed\n" + "\n".join(fetched.errors))
    store.upsert_games(fetched.games)

    # 2. Grade anything that has finished.
    to_grade = grading.newly_gradable(store.games_between(start, now))
    for g in to_grade:
        grading.apply(g)
    store.save_results(to_grade)
    summary.graded = len(to_grade)

    upcoming = store.games_between(now, end)

    if run == EVENING:
        # 3. Results recap for everything graded since the last recap.
        unreported = store.unreported_graded(now - RESULTS_LOOKBACK, now)
        if any(g.has_entry for g in unreported):
            season = stats.summarize(store.all_graded(), now, period="season", leagues=list(cfg.leagues))
            messenger.send_results(unreported, season)
            summary.results_sent = len(unreported)
        if unreported and persist:
            store.mark_reported(unreported)

        # 4. Tomorrow's slate.
        to_send = slate.unsent_slate(upcoming, now, end)
        if to_send:
            sent = messenger.send_slate(to_send)
            if persist:
                store.save_message_ids(sent)
            summary.slate_sent = len(to_send)

    if run == MORNING:
        unpicked = slate.unpicked_not_started(upcoming, now)
        if unpicked:
            messenger.send_reminder(unpicked)
            summary.reminded = len(unpicked)

    log.info("run complete %s", summary)
    return summary


def build_messenger(cfg: Config) -> Messenger:
    if cfg.dry_run:
        from messaging.console import ConsoleMessenger

        return ConsoleMessenger(cfg.tz, list(cfg.leagues))
    from messaging.discord.client import DiscordClient
    from messaging.discord.messenger import DiscordMessenger

    secrets = cached_secrets()
    return DiscordMessenger(DiscordClient(secrets.bot_token), secrets.user_id, cfg.tz, list(cfg.leagues))


def handler(event: dict[str, Any], context: Any = None) -> dict[str, Any]:
    cfg = Config.from_env()
    run = (event or {}).get("run")
    now = parse_iso(event["now"]) if (event or {}).get("now") else utc_now()
    messenger = build_messenger(cfg)
    try:
        summary = run_once(run, now, cfg, DynamoStore(cfg.table_name), messenger)
    except Exception as exc:
        log.exception("scheduled run failed")
        try:
            messenger.send_alert(f"⚠️ {run} run failed: {type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            log.exception("could not send failure alert")
        raise
    return summary.__dict__
