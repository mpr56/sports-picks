"""Discord implementation of the Messenger interface."""

from __future__ import annotations

from datetime import datetime
from typing import Callable
from zoneinfo import ZoneInfo

from core.models import Game, League, SentMessage, utc_now
from core.stats import Summary
from core.slate import by_league
from messaging.discord import cards, render
from messaging.discord.client import DiscordClient


class DiscordMessenger:
    def __init__(
        self,
        client: DiscordClient,
        user_id: str,
        tz: ZoneInfo,
        leagues: list[League],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self.client = client
        self.user_id = user_id
        self.tz = tz
        self.leagues = list(leagues)
        self.clock = clock

    @property
    def channel(self) -> str:
        return self.client.dm_channel_id(self.user_id)

    def send_slate(self, games: list[Game]) -> list[SentMessage]:
        sent = []
        now = self.clock()
        for league, league_games in by_league(games, self.leagues):
            for payload, part in cards.slate_messages(league, league_games, self.tz, now):
                msg = self.client.send_message(self.channel, payload)
                sent.append(SentMessage(message_id=msg["id"], games=part))
        return sent

    def send_reminder(self, games: list[Game]) -> None:
        for payload, _ in render.reminder_messages(games, self.tz, self.clock()):
            self.client.send_message(self.channel, payload)

    def send_results(self, graded: list[Game], summary: Summary) -> None:
        for payload in render.results_messages(graded, summary, self.tz):
            self.client.send_message(self.channel, payload)

    def update_slate_message(self, message_id: str, games: list[Game], timeout: float | None = None) -> None:
        """Re-render a slate message after a pick made elsewhere. Clearing
        `content` also converts a v2 (button) slate into a card."""
        if not games:
            return
        payload = cards.slate_card(games[0].league, games, self.tz, self.clock())
        self.client.edit_message(self.channel, message_id, {**payload, "content": ""}, timeout=timeout)

    def send_alert(self, text: str) -> None:
        for part in render.split_content(text):
            self.client.send_message(self.channel, {"content": part})
