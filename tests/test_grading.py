from core.grading import grade, newly_gradable
from core.models import Result, Status
from tests.conftest import final, make_game


def test_win_and_loss():
    assert grade(final(make_game(pick="BOS"), 112, 104)) == Result.WIN
    assert grade(final(make_game(pick="LAL"), 112, 104)) == Result.LOSS


def test_no_pick():
    assert grade(final(make_game(), 112, 104)) == Result.NO_PICK


def test_tie_is_push():
    assert grade(final(make_game(pick="BOS"), 20, 20)) == Result.PUSH


def test_tie_without_pick_is_no_pick():
    assert grade(final(make_game(), 20, 20)) == Result.NO_PICK


def test_void_with_or_without_pick():
    assert grade(make_game(pick="BOS", status=Status.VOID)) == Result.VOID
    assert grade(make_game(status=Status.VOID)) == Result.VOID


def test_unfinished_stays_pending():
    assert grade(make_game(pick="BOS")) == Result.PENDING
    assert grade(make_game(pick="BOS", status=Status.LIVE)) == Result.PENDING


def test_final_without_winner_stays_pending():
    g = make_game(pick="BOS", status=Status.FINAL)
    assert grade(g) == Result.PENDING


def test_newly_gradable_skips_already_graded_and_unfinished():
    done = final(make_game(pick="BOS"), 1, 0)
    already = final(make_game(pick="BOS"), 1, 0)
    already.result = Result.WIN
    live = make_game(status=Status.LIVE)
    assert newly_gradable([done, already, live]) == [done]
