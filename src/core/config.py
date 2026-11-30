"""Runtime config (env vars) and secrets (env vars locally, SSM in Lambda)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import time
from functools import lru_cache
from zoneinfo import ZoneInfo

from core.models import League

SECRET_NAMES = ("DISCORD_BOT_TOKEN", "DISCORD_PUBLIC_KEY", "DISCORD_APP_ID", "DISCORD_USER_ID")


def _parse_time(value: str) -> time:
    hh, _, mm = value.partition(":")
    return time(int(hh), int(mm or 0))


def _bool(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Config:
    table_name: str = "picks-bot"
    timezone: str = "Australia/Sydney"
    evening_time: time = time(18, 0)
    morning_time: time = time(4, 0)
    leagues: tuple[League, ...] = (League.NBA, League.NFL)
    slate_hours: int = 24
    lookback_hours: int = 36
    dry_run: bool = False
    ssm_prefix: str = "/picks-bot"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "Config":
        e = os.environ if env is None else env
        d = cls()
        return cls(
            table_name=e.get("TABLE_NAME", d.table_name),
            timezone=e.get("TIMEZONE", d.timezone),
            evening_time=_parse_time(e["EVENING_TIME"]) if e.get("EVENING_TIME") else d.evening_time,
            morning_time=_parse_time(e["MORNING_TIME"]) if e.get("MORNING_TIME") else d.morning_time,
            leagues=tuple(League(x.strip().upper()) for x in e["LEAGUES"].split(",") if x.strip())
            if e.get("LEAGUES")
            else d.leagues,
            slate_hours=int(e.get("SLATE_HOURS", d.slate_hours)),
            lookback_hours=int(e.get("LOOKBACK_HOURS", d.lookback_hours)),
            dry_run=_bool(e.get("DRY_RUN")),
            ssm_prefix=e.get("SSM_PREFIX", d.ssm_prefix).rstrip("/"),
        )


@dataclass(frozen=True)
class Secrets:
    bot_token: str
    public_key: str
    app_id: str
    user_id: str


def load_secrets(cfg: Config, env: dict[str, str] | None = None) -> Secrets:
    """Env vars win (local dev); anything missing is read from SSM."""
    e = os.environ if env is None else env
    values = {n: e[n] for n in SECRET_NAMES if e.get(n)}
    missing = [n for n in SECRET_NAMES if n not in values]
    if missing:
        import boto3

        ssm = boto3.client("ssm")
        names = [f"{cfg.ssm_prefix}/{n}" for n in missing]
        resp = ssm.get_parameters(Names=names, WithDecryption=True)
        for p in resp["Parameters"]:
            values[p["Name"].rsplit("/", 1)[-1]] = p["Value"]
        still = [n for n in SECRET_NAMES if n not in values]
        if still:
            raise RuntimeError(f"missing secrets: {', '.join(still)} (looked in env and SSM {cfg.ssm_prefix}/)")
    return Secrets(
        bot_token=values["DISCORD_BOT_TOKEN"],
        public_key=values["DISCORD_PUBLIC_KEY"],
        app_id=values["DISCORD_APP_ID"],
        user_id=values["DISCORD_USER_ID"],
    )


@lru_cache(maxsize=1)
def cached_secrets() -> Secrets:
    return load_secrets(Config.from_env())
