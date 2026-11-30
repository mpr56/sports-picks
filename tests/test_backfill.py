import importlib.util
from datetime import timedelta
from pathlib import Path

from core.models import Result
from core.store import MemoryStore
from tests.conftest import NOW, final, make_game

spec = importlib.util.spec_from_file_location("backfill_v2", Path(__file__).parents[1] / "scripts" / "backfill_v2.py")
backfill_v2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(backfill_v2)


def v1_graded(store, pick="BOS", hs=112, as_=104, reported=True):
    g = final(make_game(NOW - timedelta(days=1), pick=pick), hs, as_)
    g.result = Result.WIN if pick == g.winner else (Result.NO_PICK if pick is None else Result.LOSS)
    g.reported = reported
    store.upsert_games([g])
    store.save_results([g])
    store._set(g, {"reported": reported, "pick": pick})
    return g


def test_dry_run_reports_but_does_not_write():
    store = MemoryStore()
    g = v1_graded(store)
    lines = []
    assert backfill_v2.backfill(store, apply=False, out=lines.append) == 1
    assert "actual_home_margin None -> 8" in lines[0]
    assert store.get_game(g.league, g.event_id).actual_home_margin is None


def test_apply_fills_accuracy_and_keeps_pick_result_and_reported():
    store = MemoryStore()
    g = v1_graded(store)
    nopick = v1_graded(store, pick=None, hs=90, as_=100)
    backfill_v2.backfill(store, apply=True, out=lambda _: None)
    got = store.get_game(g.league, g.event_id)
    assert (got.actual_home_margin, got.actual_total) == (8, 216)
    assert got.pick == "BOS" and got.result == Result.WIN and got.reported is True
    assert store.get_game(nopick.league, nopick.event_id).actual_total == 190
    # Idempotent.
    assert backfill_v2.backfill(store, apply=True, out=lambda _: None) == 0
