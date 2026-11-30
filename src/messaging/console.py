"""A Messenger that logs rendered Discord payloads instead of sending them (DRY_RUN)."""

from __future__ import annotations

import json
import logging
from datetime import datetime
from itertools import count
from typing import Callable
from zoneinfo import ZoneInfo

from core.models import Game, League, SentMessage, utc_now
from core.stats import Summary
from core.slate import by_league
from messaging.discord import cards, render

log = logging.getLogger(__name__)


class ConsoleMessenger:
    dry_run = True

    def __init__(
        self,
        tz: ZoneInfo,
        leagues: list[League],
        clock: Callable[[], datetime] = utc_now,
        out: Callable[[str], None] | None = None,
    ) -> None:
        self.tz = tz
        self.leagues = list(leagues)
        self.clock = clock
        self.out = out or log.info
        self._ids = count(1)

    def _emit(self, kind: str, payload: dict) -> None:
        if payload.get("flags", 0) & cards.IS_COMPONENTS_V2:
            self.out(f"--- {kind} ---\n{cards.to_text(payload)}")
            log.debug("payload %s", json.dumps(payload))
            return
        self.out(f"--- {kind} ---\n{payload.get('content', '')}")
        for row in payload.get("components", []):
            labels = "  ".join(
                f"[{b['label']}{' (off)' if b.get('disabled') else ''}]" for b in row["components"]
            )
            self.out(labels)
        log.debug("payload %s", json.dumps(payload))

    def send_slate(self, games: list[Game]) -> list[SentMessage]:
        sent = []
        for league, league_games in by_league(games, self.leagues):
            for payload, part in cards.slate_messages(league, league_games, self.tz, self.clock()):
                self._emit("slate", payload)
                sent.append(SentMessage(message_id=f"dry-{next(self._ids)}", games=part))
        return sent

    def send_reminder(self, games: list[Game]) -> None:
        for payload, _ in render.reminder_messages(games, self.tz, self.clock()):
            self._emit("reminder", payload)

    def send_results(self, graded: list[Game], summary: Summary) -> None:
        for payload in render.results_messages(graded, summary, self.tz):
            self._emit("results", payload)

    def update_slate_message(self, message_id: str, games: list[Game], timeout: float | None = None) -> None:
        if games:
            self._emit(f"edit {message_id}", cards.slate_card(games[0].league, games, self.tz, self.clock()))

    def send_alert(self, text: str) -> None:
        self._emit("alert", {"content": text})
