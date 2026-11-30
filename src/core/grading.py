"""Pure grading functions."""

from __future__ import annotations

from core.models import TIE, Game, Result, Status


def grade(game: Game) -> Result:
    if game.status == Status.VOID:
        return Result.VOID
    if game.status != Status.FINAL or game.winner is None:
        return Result.PENDING
    if game.pick is None:
        return Result.NO_PICK
    if game.winner == TIE:
        return Result.PUSH
    return Result.WIN if game.pick == game.winner else Result.LOSS


def newly_gradable(games: list[Game]) -> list[Game]:
    """Games still marked pending that now have a definite result."""
    return [g for g in games if g.result == Result.PENDING and grade(g) != Result.PENDING]
