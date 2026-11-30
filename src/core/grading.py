"""Pure grading functions.

Sign conventions (all internal margins are from the home side):
  actual_home_margin = home_score - away_score
  actual margin for my team = actual_home_margin if I picked home, else its negative
  margin_error = predicted margin - actual margin for my team   (+ = I overrated my team)
  total_error  = predicted total  - actual total                (+ = I guessed high)
"""

from __future__ import annotations

from typing import Any

from core.models import ACCURACY_FIELDS, TIE, Game, Result, Status
from core.parse import tidy


def grade(game: Game) -> Result:
    if game.status == Status.VOID:
        return Result.VOID
    if game.status != Status.FINAL or game.winner is None:
        return Result.PENDING
    if not game.has_entry:
        return Result.NO_PICK
    if game.pick is None:  # unsure, no lean
        return Result.UNSURE_SKIP
    if game.winner == TIE:
        return Result.PUSH
    return Result.WIN if game.pick == game.winner else Result.LOSS


def margin_for(game: Game, team: str) -> int | None:
    """Final margin from `team`'s side (negative if they lost)."""
    if game.home_score is None or game.away_score is None:
        return None
    home_margin = game.home_score - game.away_score
    return home_margin if team == game.home else -home_margin


def accuracy(game: Game) -> dict[str, Any]:
    out: dict[str, Any] = {f: None for f in ACCURACY_FIELDS}
    if game.status != Status.FINAL or game.home_score is None or game.away_score is None:
        return out
    out["actual_home_margin"] = game.home_score - game.away_score
    out["actual_total"] = game.home_score + game.away_score

    if game.pick is not None and game.pick_margin is not None:
        err = game.pick_margin - margin_for(game, game.pick)
        out["margin_error"], out["abs_margin_error"] = tidy(err), tidy(abs(err))

    # Totals don't need a team, so a no-lean unsure pick's total still counts.
    if game.pick_total is not None:
        err = game.pick_total - out["actual_total"]
        out["total_error"], out["abs_total_error"] = tidy(err), tidy(abs(err))
    return out


def apply(game: Game) -> Game:
    """Set result and accuracy fields on the game (in place) and return it."""
    game.result = grade(game)
    for field, value in accuracy(game).items():
        setattr(game, field, value)
    return game


def newly_gradable(games: list[Game]) -> list[Game]:
    """Games still marked pending that now have a definite result."""
    return [g for g in games if g.result == Result.PENDING and grade(g) != Result.PENDING]
