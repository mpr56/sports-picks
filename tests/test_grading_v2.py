import pytest

from core.grading import accuracy, apply, grade
from core.models import Confidence, League, Result, Status
from tests.conftest import final, make_game

C, U = Confidence.CONFIDENT, Confidence.UNSURE


def pick(home, away, team, margin=None, total=None, league=League.NBA, confidence=C):
    return make_game(
        league=league,
        home=home,
        away=away,
        pick=team,
        pick_margin=margin,
        pick_total=total,
        confidence=confidence,
    )


# The worked examples from the brief, section 6.
@pytest.mark.parametrize(
    "game,home_score,away_score,actual_for_me,margin_error,result",
    [
        (pick("BOS", "LAL", "BOS", 6), 112, 104, 8, -2, Result.WIN),
        (pick("BOS", "LAL", "LAL", 4), 110, 106, -4, 8, Result.LOSS),
        (pick("KC", "BUF", "KC", 3, league=League.NFL), 27, 20, 7, -4, Result.WIN),
        (pick("KC", "BUF", "BUF", 7, league=League.NFL), 24, 24, 0, 7, Result.PUSH),
    ],
)
def test_worked_examples(game, home_score, away_score, actual_for_me, margin_error, result):
    final(game, home_score, away_score)
    apply(game)
    assert game.result == result
    home_margin = home_score - away_score
    assert game.actual_home_margin == home_margin
    assert (home_margin if game.pick == game.home else -home_margin) == actual_for_me
    assert game.margin_error == margin_error
    assert game.abs_margin_error == abs(margin_error)


def test_wrong_winner_is_a_big_margin_miss():
    g = final(pick("BOS", "LAL", "BOS", 6), 100, 104)  # said BOS by 6, lost by 4
    assert accuracy(g)["margin_error"] == 10


def test_decimal_margin():
    g = final(pick("BOS", "LAL", "BOS", 6.5), 112, 104)
    assert accuracy(g)["margin_error"] == -1.5
    assert accuracy(g)["abs_margin_error"] == 1.5


def test_totals():
    g = final(pick("BOS", "LAL", "BOS", 6, total=224), 112, 104)  # 216
    acc = accuracy(g)
    assert acc["actual_total"] == 216
    assert acc["total_error"] == 8 and acc["abs_total_error"] == 8
    low = final(pick("BOS", "LAL", "BOS", total=200), 112, 104)
    assert accuracy(low)["total_error"] == -16


def test_no_margin_given_means_no_margin_error():
    g = final(pick("BOS", "LAL", "BOS"), 112, 104)
    acc = accuracy(g)
    assert acc["margin_error"] is None and acc["actual_home_margin"] == 8


def test_unsure_with_lean_is_graded_like_a_pick():
    g = final(pick("BOS", "LAL", "LAL", 2, confidence=U), 110, 106)
    apply(g)
    assert g.result == Result.LOSS
    assert g.margin_error == 6
    assert g.confidence == U


def test_unsure_no_lean_is_skip_but_total_still_graded():
    g = final(pick("BOS", "LAL", None, total=220, confidence=U), 112, 104)
    apply(g)
    assert g.result == Result.UNSURE_SKIP
    assert g.margin_error is None
    assert g.total_error == 4


def test_unsure_no_lean_tie_is_still_skip():
    g = final(pick("KC", "BUF", None, confidence=U, league=League.NFL), 20, 20)
    assert grade(g) == Result.UNSURE_SKIP


def test_v1_pick_without_confidence_is_graded():
    g = final(make_game(home="BOS", away="LAL", pick="BOS"), 112, 104)
    assert g.confidence is None and g.effective_confidence == C
    assert grade(g) == Result.WIN


def test_void_has_no_accuracy():
    g = pick("BOS", "LAL", "BOS", 6, total=220)
    g.status = Status.VOID
    apply(g)
    assert g.result == Result.VOID
    assert all(v is None for v in accuracy(g).values())


def test_not_final_is_pending_with_no_accuracy():
    g = pick("BOS", "LAL", "BOS", 6)
    g.status, g.home_score, g.away_score = Status.LIVE, 50, 40
    apply(g)
    assert g.result == Result.PENDING and g.actual_home_margin is None
