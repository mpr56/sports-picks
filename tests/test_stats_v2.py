from datetime import datetime, timedelta, timezone

import pytest

from core import grading
from core.models import Confidence, League, Status
from core.stats import period_start, season_start, summarize
from tests.conftest import NOW, final, make_game

C, U = Confidence.CONFIDENT, Confidence.UNSURE


def played(
    home_score,
    away_score,
    pick="BOS",
    margin=None,
    total=None,
    note=None,
    confidence=C,
    league=League.NBA,
    days_ago=1,
):
    g = make_game(
        NOW - timedelta(days=days_ago),
        league=league,
        pick=pick,
        pick_margin=margin,
        pick_total=total,
        pick_note=note,
        confidence=confidence,
    )
    return grading.apply(final(g, home_score, away_score))


def test_headline_is_confident_only_and_unsure_has_its_own_line():
    games = [
        played(110, 100, margin=6),  # confident win
        played(100, 110, margin=6),  # confident loss
        played(110, 100, confidence=U),  # unsure lean win
        played(100, 110, confidence=U),  # unsure lean loss
        played(100, 110, pick=None, confidence=U),  # unsure skip
        played(110, 100, pick=None, confidence=None),  # never touched -> no_pick
    ]
    s = summarize(games, NOW)
    assert (s.winners.wins, s.winners.losses) == (1, 1)
    assert (s.unsure_leans.wins, s.unsure_leans.losses) == (1, 1)
    assert s.unsure_skipped == 1
    assert s.unsure_rate == pytest.approx(3 / 5)  # 3 unsure of 5 entries


def test_confidence_filter():
    games = [played(110, 100), played(100, 110, confidence=U)]
    assert summarize(games, NOW, confidence="unsure").winners.losses == 1
    assert summarize(games, NOW, confidence="unsure").winners.wins == 0
    assert summarize(games, NOW, confidence="all").winners.decided == 2


def test_v1_picks_count_as_confident():
    v1 = played(110, 100, confidence=None)
    assert summarize([v1], NOW).winners.wins == 1


def test_margin_metrics_per_league():
    games = [
        played(112, 104, margin=6),  # off by -2
        played(110, 100, margin=20),  # off by +10
        played(100, 104, margin=4),  # lost by 4 -> +8
        played(27, 20, margin=3, league=League.NFL),  # -4
        played(110, 100, margin=None),  # no margin -> skipped
    ]
    s = summarize(games, NOW, leagues=[League.NBA, League.NFL])
    nba, nfl = s.margins[League.NBA], s.margins[League.NFL]
    assert nba.n == 3
    assert nba.mae == pytest.approx((2 + 10 + 8) / 3)
    assert nba.bias == pytest.approx((-2 + 10 + 8) / 3)
    assert nba.within == {3: pytest.approx(1 / 3), 5: pytest.approx(1 / 3), 10: pytest.approx(1)}
    assert nfl.n == 1 and nfl.mae == 4 and nfl.bias == -4
    assert nfl.within == {3: 0, 8: 1, 16: 1}  # a field goal / 1 score / 2 scores


def test_league_filter_isolates_scales():
    games = [played(112, 104, margin=6), played(27, 20, margin=3, league=League.NFL)]
    s = summarize(games, NOW, league=League.NFL)
    assert list(s.margins) == [League.NFL]
    assert s.winners.decided == 1


def test_close_vs_blowout_by_predicted_margin():
    games = [
        played(110, 105, margin=5),  # close (nba <= 5), win
        played(100, 104, margin=3),  # close, loss
        played(120, 100, margin=12),  # blowout, win
        played(24, 21, margin=6, league=League.NFL),  # close (nfl: one score, <= 8), win
        played(24, 14, margin=12.5, league=League.NFL),  # blowout (two scores), win
    ]
    s = summarize(games, NOW)
    assert (s.close.wins, s.close.losses) == (2, 1)
    assert (s.blowout.wins, s.blowout.losses) == (2, 0)


def test_totals_per_league():
    games = [
        played(112, 104, total=224),  # +8
        played(110, 100, total=200),  # -10
        played(27, 20, total=44, league=League.NFL),  # -3
        played(110, 100, pick=None, confidence=U, total=215),  # no-lean unsure: excluded by default
    ]
    s = summarize(games, NOW)
    assert s.totals[League.NBA].n == 2
    assert s.totals[League.NBA].mae == 9 and s.totals[League.NBA].bias == -1
    assert s.totals[League.NFL].bias == -3
    assert summarize(games, NOW, confidence="all").totals[League.NBA].n == 3


def test_notes_vs_no_notes():
    games = [
        played(110, 100, note="tatum back"),
        played(100, 110, note="gut"),
        played(110, 100),
        played(110, 100, note="   ".strip() or None),
    ]
    s = summarize(games, NOW)
    assert (s.with_note.wins, s.with_note.losses) == (1, 1)
    assert (s.without_note.wins, s.without_note.losses) == (2, 0)


def test_periods():
    games = [played(110, 100, days_ago=d) for d in (1, 6, 20, 200)]
    assert summarize(games, NOW, period="7d").winners.wins == 2
    assert summarize(games, NOW, period="30d").winners.wins == 3
    assert summarize(games, NOW, period="all").winners.wins == 4
    # NOW is 30 Nov 2026 -> season since 1 Aug 2026; 200 days ago is May.
    assert summarize(games, NOW, period="season").winners.wins == 3


def test_season_start_rolls_over_in_august():
    assert season_start(datetime(2026, 11, 30, tzinfo=timezone.utc)) == datetime(2026, 8, 1, tzinfo=timezone.utc)
    assert season_start(datetime(2027, 3, 1, tzinfo=timezone.utc)) == datetime(2026, 8, 1, tzinfo=timezone.utc)
    assert season_start(datetime(2027, 8, 1, tzinfo=timezone.utc)) == datetime(2027, 8, 1, tzinfo=timezone.utc)
    with pytest.raises(ValueError):
        period_start("fortnight", NOW)


def test_void_and_pending_excluded():
    void = make_game(NOW - timedelta(days=1), pick="BOS", confidence=C, status=Status.VOID)
    grading.apply(void)
    pending = make_game(NOW + timedelta(hours=1), pick="BOS", confidence=C)
    s = summarize([void, pending], NOW)
    assert s.winners.decided == 0 and s.unsure_rate is None and s.margins == {}


def test_empty():
    s = summarize([], NOW)
    assert s.winners.hit_rate is None and s.streak is None and s.totals == {}


def ranged(home_score, away_score, pick, label, mid, league=League.NBA):
    g = played(home_score, away_score, pick=pick, margin=mid, league=league)
    g.pick_margin_text = label
    return g


def test_range_hit_rate():
    from core.stats import range_hit

    games = [
        ranged(110, 105, "BOS", "4–6", 5),  # won by 5: in 4–6
        ranged(110, 108, "BOS", "4–6", 5),  # won by 2: outside
        ranged(100, 110, "BOS", "1–3", 2),  # lost: outside
        ranged(130, 100, "BOS", "11+", 13),  # won by 30: open-ended range
        played(110, 104, margin=6),  # exact margin via Note ("6" isn't a label): not counted
    ]
    games[-1].pick_margin_text = "6"
    assert [range_hit(g) for g in games] == [True, False, False, True, None]
    m = summarize(games, NOW).margins[League.NBA]
    assert (m.range_n, m.range_hit) == (4, 0.5)
    assert m.n == 5  # exact margins still count toward the usual margin stats


def test_range_hit_nfl_labels():
    from core.stats import range_hit

    assert range_hit(ranged(24, 17, "BOS", "4–8", 6, league=League.NFL)) is True  # won by 7: one score
    assert range_hit(ranged(24, 14, "BOS", "4–8", 6, league=League.NFL)) is False  # won by 10: two scores
    assert range_hit(ranged(24, 17, "BOS", "4–6", 5, league=League.NFL)) is None  # not an NFL range


def test_no_range_picks_no_rate():
    m = summarize([played(110, 104, margin=6)], NOW).margins[League.NBA]
    assert (m.range_n, m.range_hit) == (0, None)
