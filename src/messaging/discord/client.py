"""Discord REST calls. No gateway connection needed."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

log = logging.getLogger(__name__)

API = "https://discord.com/api/v10"
USER_AGENT = "DiscordBot (daily-picks-bot, 1.0)"

# Survives across invocations in a warm Lambda container.
_dm_channel_cache: dict[str, str] = {}


class DiscordError(Exception):
    pass


class DiscordClient:
    def __init__(self, token: str, http: httpx.Client | None = None, timeout: float = 10.0) -> None:
        self.http = http or httpx.Client(
            base_url=API,
            timeout=timeout,
            headers={"Authorization": f"Bot {token}", "User-Agent": USER_AGENT},
        )

    def _request(self, method: str, path: str, json: Any = None, timeout: float | None = None) -> Any:
        for attempt in range(3):
            kwargs: dict[str, Any] = {"json": json}
            if timeout is not None:
                kwargs["timeout"] = timeout
            resp = self.http.request(method, path, **kwargs)
            if resp.status_code == 429 and attempt < 2:
                retry = float(resp.json().get("retry_after", 1.0))
                log.warning("discord rate limited on %s %s, retrying in %.2fs", method, path, retry)
                time.sleep(min(retry, 5.0))
                continue
            if resp.status_code >= 400:
                raise DiscordError(f"{method} {path} -> {resp.status_code}: {resp.text[:500]}")
            return resp.json() if resp.content else None
        raise DiscordError(f"{method} {path} rate limited")

    def dm_channel_id(self, user_id: str) -> str:
        if user_id not in _dm_channel_cache:
            data = self._request("POST", "/users/@me/channels", {"recipient_id": user_id})
            _dm_channel_cache[user_id] = data["id"]
        return _dm_channel_cache[user_id]

    def send_message(self, channel_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", f"/channels/{channel_id}/messages", payload)

    def edit_message(
        self, channel_id: str, message_id: str, payload: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        return self._request("PATCH", f"/channels/{channel_id}/messages/{message_id}", payload, timeout)

    def list_app_emojis(self, app_id: str) -> list[dict[str, Any]]:
        return self._request("GET", f"/applications/{app_id}/emojis")["items"]

    def create_app_emoji(self, app_id: str, name: str, image_data_uri: str) -> dict[str, Any]:
        return self._request("POST", f"/applications/{app_id}/emojis", {"name": name, "image": image_data_uri})

    def delete_app_emoji(self, app_id: str, emoji_id: str) -> None:
        self._request("DELETE", f"/applications/{app_id}/emojis/{emoji_id}")

    def overwrite_global_commands(self, app_id: str, commands: list[dict[str, Any]]) -> Any:
        return self._request("PUT", f"/applications/{app_id}/commands", commands)
