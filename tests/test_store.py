from datetime import timedelta

import boto3
import pytest
from moto import mock_aws

from core.models import Confidence, PickEntry, Result, SentMessage, Status
from core.store import DynamoStore, GameNotFound, InvalidTeam, MemoryStore, PickLocked
from tests.conftest import NOW, final, make_game


def create_table(resource, name="picks-bot"):
    resource.create_table(
        TableName=name,
        KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
        AttributeDefinitions=[
            {"AttributeName": "PK", "AttributeType": "S"},
            {"AttributeName": "SK", "AttributeType": "S"},
            {"AttributeName": "gid", "AttributeType": "S"},
        ],
        GlobalSecondaryIndexes=[
            {
                "IndexName": "by_gid",
                "KeySchema": [{"AttributeName": "gid", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "ALL"},
                "ProvisionedThroughput": {"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
            }
        ],
        ProvisionedThroughput={"ReadCapacityUnits": 1, "WriteCapacityUnits": 1},
    )


@pytest.fixture(params=["memory", "dynamo"])
def store(request, monkeypatch):
    if request.param == "memory":
        yield MemoryStore()
        return
    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-southeast-2")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        resource = boto3.resource("dynamodb")
        create_table(resource)
        yield DynamoStore("picks-bot", resource)


def test_roundtrip_and_range(store):
    a = make_game(NOW + timedelta(hours=1))
    b = make_game(NOW + timedelta(hours=30))
    store.upsert_games([a, b])
    got = store.games_between(NOW, NOW + timedelta(hours=24))
    assert [g.gid for g in got] == [a.gid]
    assert got[0] == a
    assert store.get_game(a.league, a.event_id) == a


def test_range_end_is_inclusive_of_exact_start(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    assert store.games_between(g.start_time, g.start_time) == [g]


def test_upsert_never_clears_pick_or_message_id(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    store.save_pick(g.league, g.event_id, "BOS", NOW)
    store.save_message_ids([SentMessage("m1", [g])])

    refreshed = make_game(g.start_time, event_id=g.event_id, status=Status.LIVE)
    refreshed.home_score, refreshed.away_score = 10, 8
    store.upsert_games([refreshed])

    got = store.get_game(g.league, g.event_id)
    assert got.pick == "BOS" and got.picked_at == NOW
    assert got.discord_message_id == "m1"
    assert got.status == Status.LIVE and got.home_score == 10


def test_start_time_change_moves_item_and_keeps_pick(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    store.save_pick(g.league, g.event_id, "LAL", NOW)

    moved = make_game(NOW + timedelta(days=3), event_id=g.event_id)
    store.upsert_games([moved])

    assert store.games_between(NOW, NOW + timedelta(hours=24)) == []
    got = store.get_game(g.league, g.event_id)
    assert got.start_time == moved.start_time
    assert got.pick == "LAL"


def test_save_pick_switches_and_locks(store):
    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    assert store.save_pick(g.league, g.event_id, "BOS", NOW).pick == "BOS"
    assert store.save_pick(g.league, g.event_id, "LAL", NOW).pick == "LAL"
    with pytest.raises(PickLocked):
        store.save_pick(g.league, g.event_id, "BOS", g.start_time)
    with pytest.raises(InvalidTeam):
        store.save_pick(g.league, g.event_id, "NYK", NOW)
    with pytest.raises(GameNotFound):
        store.save_pick(g.league, "nope", "BOS", NOW)
    assert store.get_game(g.league, g.event_id).pick == "LAL"


def test_save_pick_locked_when_not_scheduled(store):
    g = make_game(NOW + timedelta(hours=2), status=Status.VOID)
    store.upsert_games([g])
    with pytest.raises(PickLocked):
        store.save_pick(g.league, g.event_id, "BOS", NOW)


def test_results_and_reporting(store):
    g = final(make_game(NOW - timedelta(hours=5), pick="BOS"), 100, 90)
    other = make_game(NOW - timedelta(hours=4))
    store.upsert_games([g, other])
    g.result = Result.WIN
    store.save_results([g])

    assert [x.gid for x in store.all_graded()] == [g.gid]
    unreported = store.unreported_graded(NOW - timedelta(days=1), NOW)
    assert [x.gid for x in unreported] == [g.gid]
    store.mark_reported(unreported)
    assert store.unreported_graded(NOW - timedelta(days=1), NOW) == []


def test_games_for_message(store):
    a, b, c = (make_game(NOW + timedelta(hours=h)) for h in (1, 2, 3))
    store.upsert_games([a, b, c])
    store.save_message_ids([SentMessage("m1", [a, b]), SentMessage("m2", [c])])
    assert {g.gid for g in store.games_for_message("m1", a.start_time)} == {a.gid, b.gid}
    assert [g.gid for g in store.get_games([c.gid, "NBA#missing"])] == [c.gid]


def test_store_returns_copies(store):
    g = make_game(NOW + timedelta(hours=1))
    store.upsert_games([g])
    got = store.get_game(g.league, g.event_id)
    got.pick = "BOS"
    assert store.get_game(g.league, g.event_id).pick is None


def test_full_pick_entry_roundtrip_and_replace(store):
    from core.models import Confidence, PickEntry

    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    entry = PickEntry(
        confidence=Confidence.CONFIDENT,
        team="BOS",
        margin=6.5,
        margin_text=" by 6.5 ",
        total=224,
        total_text="224",
        note="tatum back",
    )
    saved = store.save_pick(g.league, g.event_id, entry, NOW)
    got = store.get_game(g.league, g.event_id)
    for x in (saved, got):
        assert x.confidence == Confidence.CONFIDENT and x.pick == "BOS"
        assert x.pick_margin == 6.5 and isinstance(x.pick_margin, float)
        assert x.pick_total == 224 and isinstance(x.pick_total, int)
        assert x.pick_margin_text == "by 6.5" and x.pick_note == "tatum back"

    # Switching to unsure with no lean clears every pick field.
    store.save_pick(g.league, g.event_id, PickEntry(confidence=Confidence.UNSURE, note="  "), NOW)
    got = store.get_game(g.league, g.event_id)
    assert got.confidence == Confidence.UNSURE and got.pick is None
    assert got.pick_margin is None and got.pick_total is None and got.pick_note is None
    assert got.has_entry


def test_confident_pick_needs_team(store):
    from core.models import Confidence, PickEntry

    g = make_game(NOW + timedelta(hours=2))
    store.upsert_games([g])
    with pytest.raises(InvalidTeam):
        store.save_pick(g.league, g.event_id, PickEntry(confidence=Confidence.CONFIDENT), NOW)


def test_save_results_persists_accuracy_without_touching_reported(store):
    from core import grading

    g = final(make_game(NOW - timedelta(hours=5), pick="BOS", pick_margin=6.5, pick_total=220), 112, 104)
    store.upsert_games([g])
    store.mark_reported([g])
    grading.apply(g)
    store.save_results([g])
    got = store.get_game(g.league, g.event_id)
    assert got.result == Result.WIN
    assert got.actual_home_margin == 8 and got.actual_total == 216
    assert got.margin_error == -1.5 and got.total_error == 4
    assert got.reported is True


def test_update_pick_only_touches_given_fields(store):
    g = make_game()
    store.upsert_games([g])
    store.save_pick(g.league, g.event_id, PickEntry(Confidence.CONFIDENT, "BOS", 5, "4–6", 220, "220", "note"), NOW)
    saved = store.update_pick(g.league, g.event_id, {"pick": "LAL", "pick_margin": 2, "pick_margin_text": "1–3"}, NOW)
    assert (saved.pick, saved.pick_margin, saved.pick_total, saved.pick_note) == ("LAL", 2, 220, "note")
    assert store.get_game(g.league, g.event_id).pick_note == "note"


def test_update_pick_rules(store):
    g, started = make_game(), make_game(start=NOW - timedelta(minutes=1))
    store.upsert_games([g, started])
    with pytest.raises(InvalidTeam):
        store.update_pick(g.league, g.event_id, {"pick": "MIA"}, NOW)
    with pytest.raises(PickLocked):
        store.update_pick(started.league, started.event_id, {"pick_note": "x"}, NOW)
    with pytest.raises(ValueError):
        store.update_pick(g.league, g.event_id, {"result": "win"}, NOW)
