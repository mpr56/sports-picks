from datetime import timedelta

from core.models import League, Result
from core.stats import record, streak
from tests.conftest import NOW, graded

W, L, P, V, N = Result.WIN, Result.LOSS, Result.PUSH, Result.VOID, Result.NO_PICK


def seq(results, league=League.NBA, days_ago_start=20):
    return [graded(r, NOW - timedelta(days=days_ago_start - i), league) for i, r in enumerate(results)]


def test_record_ignores_push_void_no_pick():
    r = record(seq([W, W, L, P, V, N]))
    assert (r.wins, r.losses) == (2, 1)
    assert round(r.hit_rate, 3) == 0.667


def test_empty_record_has_no_hit_rate():
    assert record([]).hit_rate is None


def test_streak_newest_first_skipping_pushes():
    assert streak(seq([L, W, W, P, N, W])) == "W3"
    assert streak(seq([W, W, L])) == "L1"
    assert streak(seq([P, N])) is None


def test_streak_is_order_independent():
    games = seq([L, W, W])
    assert streak(list(reversed(games))) == "W2"
