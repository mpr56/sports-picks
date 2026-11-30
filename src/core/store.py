"""Persistence. DynamoStore is the only code that knows about DynamoDB.

MemoryStore implements the same behaviour in-process for tests and dry runs.
Both share the merge/upsert rules in `BaseStore`, so the "never clear a pick"
guarantee lives in exactly one place.
"""

from __future__ import annotations

import copy
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from core.models import (
    FIXTURE_FIELDS,
    GRADE_FIELDS,
    PICK_FIELDS,
    Confidence,
    Game,
    League,
    PickEntry,
    Result,
    SentMessage,
    Status,
    iso,
    parse_iso,
)

PK = "GAME"
GSI_NAME = "by_gid"
SK_MAX = "~"  # sorts after any SK suffix

NUMBER_FIELDS = (
    "home_score",
    "away_score",
    "pick_margin",
    "pick_total",
    "actual_home_margin",
    "actual_total",
    "margin_error",
    "abs_margin_error",
    "total_error",
    "abs_total_error",
)
TEXT_FIELDS = (
    "winner",
    "pick",
    "discord_message_id",
    "pick_margin_text",
    "pick_total_text",
    "pick_note",
    "lean_text",
)


class GameNotFound(Exception):
    pass


class PickLocked(Exception):
    def __init__(self, game: Game):
        super().__init__(f"{game.gid} is locked")
        self.game = game


class InvalidTeam(Exception):
    pass


def gid_of(league: League | str, event_id: str) -> str:
    return f"{league}#{event_id}"


# --- item <-> Game ---------------------------------------------------------


def _to_dynamo(v: Any) -> Any:
    """Python value -> something boto3's resource layer accepts (no floats)."""
    if isinstance(v, datetime):
        return iso(v)
    if isinstance(v, bool):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(str(v))
    if hasattr(v, "value"):  # enums
        return str(v)
    return v


def _from_number(v: Any) -> int | float | None:
    if v is None:
        return None
    d = Decimal(str(v))
    return int(d) if d == d.to_integral_value() else float(d)


def to_item(g: Game) -> dict[str, Any]:
    item: dict[str, Any] = {
        "PK": PK,
        "SK": g.sk,
        "gid": g.gid,
        "league": str(g.league),
        "event_id": g.event_id,
        "start_time": iso(g.start_time),
        "home": g.home,
        "away": g.away,
        "home_name": g.home_name,
        "away_name": g.away_name,
        "status": str(g.status),
        "result": str(g.result),
        "reported": g.reported,
    }
    if g.picked_at:
        item["picked_at"] = iso(g.picked_at)
    if g.confidence:
        item["confidence"] = str(g.confidence)
    for f in (*NUMBER_FIELDS, *TEXT_FIELDS):
        v = getattr(g, f)
        if v is not None:
            item[f] = _to_dynamo(v)
    return item


def from_item(item: dict[str, Any]) -> Game:
    g = Game(
        league=League(item["league"]),
        event_id=str(item["event_id"]),
        start_time=parse_iso(item["start_time"]),
        home=item["home"],
        away=item["away"],
        home_name=item["home_name"],
        away_name=item["away_name"],
        status=Status(item["status"]),
        picked_at=parse_iso(item["picked_at"]) if item.get("picked_at") else None,
        result=Result(item.get("result", Result.PENDING)),
        reported=bool(item.get("reported", False)),
        confidence=Confidence(item["confidence"]) if item.get("confidence") else None,
    )
    for f in NUMBER_FIELDS:
        setattr(g, f, _from_number(item.get(f)))
    for f in TEXT_FIELDS:
        setattr(g, f, item.get(f))
    return g


def merge_fixture(existing: Game, fresh: Game) -> Game:
    """Fresh fixture data on top of existing state. Pick/result/message id survive."""
    return replace(existing, **{f: getattr(fresh, f) for f in FIXTURE_FIELDS})


def fixture_changed(a: Game, b: Game) -> bool:
    return any(getattr(a, f) != getattr(b, f) for f in FIXTURE_FIELDS)


def _clean_text(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def pick_fields(entry: PickEntry, now: datetime) -> dict[str, Any]:
    """Everything a submission writes. Unset fields are cleared, so a new
    submission fully replaces the old one."""
    return {
        "pick": entry.team,
        "confidence": entry.confidence,
        "pick_margin": entry.margin,
        "pick_margin_text": _clean_text(entry.margin_text),
        "pick_total": entry.total,
        "pick_total_text": _clean_text(entry.total_text),
        "pick_note": _clean_text(entry.note),
        "lean_text": _clean_text(entry.lean_text),
        "picked_at": now,
    }


# --- shared behaviour ------------------------------------------------------


class BaseStore:
    # Backend primitives -----------------------------------------------------
    def _query_range(self, lo: str, hi: str) -> list[Game]: ...
    def _get_by_gid(self, gid: str) -> Game | None: ...
    def _put(self, game: Game) -> None: ...
    def _move(self, old_sk: str, game: Game) -> None: ...
    def _set(self, game: Game, fields: dict[str, Any]) -> None: ...
    def _all(self) -> list[Game]: ...
    def _set_if_open(self, game: Game, fields: dict[str, Any], now: datetime) -> Game: ...

    # Public API -------------------------------------------------------------
    def games_between(self, start: datetime, end: datetime) -> list[Game]:
        return self._query_range(iso(start), iso(end) + SK_MAX)

    def get_game(self, league: League | str, event_id: str) -> Game | None:
        return self._get_by_gid(gid_of(league, event_id))

    def get_games(self, gids: Iterable[str]) -> list[Game]:
        return [g for g in (self._get_by_gid(x) for x in gids) if g is not None]

    def upsert_games(self, games: list[Game]) -> None:
        if not games:
            return
        lo = min(g.start_time for g in games)
        hi = max(g.start_time for g in games)
        existing = {g.gid: g for g in self.games_between(lo, hi)}
        for fresh in games:
            old = existing.get(fresh.gid) or self._get_by_gid(fresh.gid)
            if old is None:
                self._put(fresh)
                continue
            merged = merge_fixture(old, fresh)
            if old.sk != merged.sk:
                self._move(old.sk, merged)
            elif fixture_changed(old, merged):
                self._set(merged, {f: getattr(merged, f) for f in FIXTURE_FIELDS})

    def save_message_ids(self, sent: list[SentMessage]) -> None:
        for msg in sent:
            for g in msg.games:
                g.discord_message_id = msg.message_id
                self._set(g, {"discord_message_id": msg.message_id})

    def save_results(self, games: list[Game]) -> None:
        """Persist result + accuracy fields. Doesn't touch picks or `reported`."""
        for g in games:
            self._set(g, {f: getattr(g, f) for f in GRADE_FIELDS})

    def mark_reported(self, games: list[Game]) -> None:
        for g in games:
            g.reported = True
            self._set(g, {"reported": True})

    def save_pick(self, league: League | str, event_id: str, entry: PickEntry | str, now: datetime) -> Game:
        """Save a pick submission, replacing any earlier one. A bare team string
        is a confident pick with no details (the v1 button behaviour)."""
        if isinstance(entry, str):
            entry = PickEntry(confidence=Confidence.CONFIDENT, team=entry)
        if entry.confidence == Confidence.CONFIDENT and entry.team is None:
            raise InvalidTeam(f"confident pick on {gid_of(league, event_id)} needs a team")
        return self.update_pick(league, event_id, pick_fields(entry, now), now)

    def update_pick(self, league: League | str, event_id: str, fields: dict[str, Any], now: datetime) -> Game:
        """Write some pick fields and leave the rest alone (v3: the dropdown
        keeps the note and total; Note keeps the team). Same lock rules as save_pick."""
        unknown = set(fields) - set(PICK_FIELDS)
        if unknown:
            raise ValueError(f"not pick fields: {sorted(unknown)}")
        game = self.get_game(league, event_id)
        if game is None:
            raise GameNotFound(gid_of(league, event_id))
        team = fields.get("pick")
        if team is not None and team not in game.teams():
            raise InvalidTeam(f"{team} not in {game.gid}")
        if game.is_locked(now):
            raise PickLocked(game)
        return self._set_if_open(game, fields, now)

    def all_graded(self) -> list[Game]:
        return [g for g in self._all() if g.result != Result.PENDING]

    def unreported_graded(self, since: datetime, until: datetime) -> list[Game]:
        return [g for g in self.games_between(since, until) if g.result != Result.PENDING and not g.reported]

    def games_for_message(self, message_id: str, around: datetime) -> list[Game]:
        window = self.games_between(around - timedelta(days=2), around + timedelta(days=2))
        return [g for g in window if g.discord_message_id == message_id]


# --- in-memory backend -----------------------------------------------------


class MemoryStore(BaseStore):
    def __init__(self) -> None:
        self.items: dict[str, Game] = {}

    def _copy(self, g: Game) -> Game:
        return copy.deepcopy(g)

    def _query_range(self, lo: str, hi: str) -> list[Game]:
        return [self._copy(self.items[sk]) for sk in sorted(self.items) if lo <= sk <= hi]

    def _get_by_gid(self, gid: str) -> Game | None:
        for g in self.items.values():
            if g.gid == gid:
                return self._copy(g)
        return None

    def _put(self, game: Game) -> None:
        self.items[game.sk] = self._copy(game)

    def _move(self, old_sk: str, game: Game) -> None:
        self.items.pop(old_sk, None)
        self._put(game)

    def _set(self, game: Game, fields: dict[str, Any]) -> None:
        stored = self.items[game.sk]
        for k, v in fields.items():
            setattr(stored, k, copy.deepcopy(v))

    def _all(self) -> list[Game]:
        return [self._copy(self.items[sk]) for sk in sorted(self.items)]

    def _set_if_open(self, game: Game, fields: dict[str, Any], now: datetime) -> Game:
        stored = self.items[game.sk]
        if stored.is_locked(now):
            raise PickLocked(self._copy(stored))
        self._set(game, fields)
        return self._copy(stored)


# --- DynamoDB backend ------------------------------------------------------


class DynamoStore(BaseStore):
    def __init__(self, table_name: str, resource: Any = None) -> None:
        if resource is None:
            import boto3

            resource = boto3.resource("dynamodb")
        self.table = resource.Table(table_name)

    def _paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            resp = self.table.query(**kwargs)
            items.extend(resp.get("Items", []))
            if "LastEvaluatedKey" not in resp:
                return items
            kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]

    def _query_range(self, lo: str, hi: str) -> list[Game]:
        from boto3.dynamodb.conditions import Key

        items = self._paginate(KeyConditionExpression=Key("PK").eq(PK) & Key("SK").between(lo, hi))
        return [from_item(i) for i in items]

    def _get_by_gid(self, gid: str) -> Game | None:
        from boto3.dynamodb.conditions import Key

        items = self._paginate(IndexName=GSI_NAME, KeyConditionExpression=Key("gid").eq(gid))
        return from_item(items[0]) if items else None

    def _put(self, game: Game) -> None:
        self.table.put_item(Item=to_item(game))

    def _move(self, old_sk: str, game: Game) -> None:
        # Put first, then delete: a failure in between leaves a duplicate rather
        # than losing the pick. Cheaper than a transaction (2 WCU vs 4).
        self._put(game)
        self.table.delete_item(Key={"PK": PK, "SK": old_sk})

    @staticmethod
    def _update_kwargs(game: Game, fields: dict[str, Any]) -> dict[str, Any]:
        sets, removes, names, values = [], [], {}, {}
        for i, (k, v) in enumerate(fields.items()):
            names[f"#f{i}"] = k
            if v is None:
                removes.append(f"#f{i}")
            else:
                sets.append(f"#f{i} = :v{i}")
                values[f":v{i}"] = _to_dynamo(v)
        expr = ""
        if sets:
            expr += "SET " + ", ".join(sets)
        if removes:
            expr += " REMOVE " + ", ".join(removes)
        return {
            "Key": {"PK": PK, "SK": game.sk},
            "UpdateExpression": expr.strip(),
            "ExpressionAttributeNames": names,
            "ExpressionAttributeValues": values,
        }

    def _set(self, game: Game, fields: dict[str, Any]) -> None:
        kwargs = self._update_kwargs(game, fields)
        kwargs["ConditionExpression"] = "attribute_exists(PK)"
        if not kwargs["ExpressionAttributeValues"]:
            del kwargs["ExpressionAttributeValues"]
        self.table.update_item(**kwargs)

    def _all(self) -> list[Game]:
        from boto3.dynamodb.conditions import Key

        return [from_item(i) for i in self._paginate(KeyConditionExpression=Key("PK").eq(PK))]

    def _set_if_open(self, game: Game, fields: dict[str, Any], now: datetime) -> Game:
        from botocore.exceptions import ClientError

        kwargs = self._update_kwargs(game, fields)
        kwargs["ExpressionAttributeNames"].update({"#st": "status", "#start": "start_time"})
        kwargs["ExpressionAttributeValues"].update({":now_lock": iso(now), ":sched": str(Status.SCHEDULED)})
        kwargs["ConditionExpression"] = "#st = :sched AND #start > :now_lock"
        kwargs["ReturnValues"] = "ALL_NEW"
        try:
            resp = self.table.update_item(**kwargs)
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise PickLocked(game) from exc
            raise
        return from_item(resp["Attributes"])
