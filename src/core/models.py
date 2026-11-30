"""Domain models. Nothing here knows about ESPN, DynamoDB or Discord."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum

TIE = "TIE"


class League(StrEnum):
    NBA = "NBA"
    NFL = "NFL"


class Status(StrEnum):
    SCHEDULED = "scheduled"
    LIVE = "live"
    FINAL = "final"
    VOID = "void"


class Result(StrEnum):
    PENDING = "pending"
    WIN = "win"
    LOSS = "loss"
    PUSH = "push"
    VOID = "void"
    NO_PICK = "no_pick"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    """UTC ISO string with a trailing Z, second precision. Sorts lexically."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass
class Game:
    league: League
    event_id: str
    start_time: datetime
    home: str
    away: str
    home_name: str
    away_name: str
    status: Status = Status.SCHEDULED
    home_score: int | None = None
    away_score: int | None = None
    winner: str | None = None  # team abbreviation, TIE, or None
    pick: str | None = None
    picked_at: datetime | None = None
    result: Result = Result.PENDING
    discord_message_id: str | None = None
    reported: bool = False  # included in a results recap yet

    @property
    def gid(self) -> str:
        """Stable identity across start-time changes."""
        return f"{self.league}#{self.event_id}"

    @property
    def sk(self) -> str:
        return f"{iso(self.start_time)}#{self.league}#{self.event_id}"

    def is_locked(self, now: datetime) -> bool:
        return self.start_time <= now or self.status != Status.SCHEDULED

    def teams(self) -> tuple[str, str]:
        return (self.away, self.home)

    def score_for(self, team: str) -> int | None:
        if team == self.home:
            return self.home_score
        if team == self.away:
            return self.away_score
        return None

    def opponent(self, team: str) -> str:
        return self.home if team == self.away else self.away


# Fields that come from the fixtures feed. Upserts only ever touch these,
# which is what guarantees a refresh never clears a pick.
FIXTURE_FIELDS = (
    "start_time",
    "home",
    "away",
    "home_name",
    "away_name",
    "status",
    "home_score",
    "away_score",
    "winner",
)


@dataclass
class SentMessage:
    message_id: str
    games: list[Game] = field(default_factory=list)


@dataclass
class Record:
    wins: int = 0
    losses: int = 0

    @property
    def decided(self) -> int:
        return self.wins + self.losses

    @property
    def hit_rate(self) -> float | None:
        return self.wins / self.decided if self.decided else None


@dataclass
class Stats:
    overall: Record
    by_league: dict[League, Record]
    last_7_days: Record
    streak: str | None  # e.g. "W3", "L1", or None
    pushes: int = 0
    voids: int = 0
    no_picks: int = 0
