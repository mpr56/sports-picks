from datetime import timedelta

from core.models import League, Result
from core.stats import compute, record, streak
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


def test_compute_full():
    nba = seq([W, W, L, W], League.NBA, days_ago_start=10)  # 10, 9, 8, 7 days ago
    nfl = seq([L, P, W], League.NFL, days_ago_start=3)  # 3, 2, 1 days ago
    pending = graded(Result.PENDING, NOW)
    s = compute(nba + nfl + [pending, graded(N, NOW, pick=None)], NOW, [League.NBA, League.NFL])

    assert (s.overall.wins, s.overall.losses) == (4, 2)
    assert (s.by_league[League.NBA].wins, s.by_league[League.NBA].losses) == (3, 1)
    assert (s.by_league[League.NFL].wins, s.by_league[League.NFL].losses) == (1, 1)
    # Last 7 days: the 7-days-ago NBA win (boundary inclusive) + NFL L, W.
    assert (s.last_7_days.wins, s.last_7_days.losses) == (2, 1)
    assert s.streak == "W1"
    assert s.pushes == 1
    assert s.no_picks == 1


def test_compute_lists_requested_leagues_even_if_empty():
    s = compute(seq([W]), NOW, [League.NBA, League.NFL])
    assert s.by_league[League.NFL].decided == 0
