"""Strength limiting: map a target Elo to search limits and mistake rates.

No engine can honestly promise an exact Elo -- ratings depend on the
opponent pool, time control and hardware -- so this is a *heuristic*
interpolation: lower targets search shallower and more often pick a
move from a bounded set of worse alternatives. That is exactly what a
learning opponent needs: plausible mistakes, not random moves.

The table is monotonic and documented, not calibrated. If you ever
measure it against real games, tune the numbers in one place here.
"""

from dataclasses import dataclass

MIN_ELO, MAX_ELO = 500, 2800


@dataclass(frozen=True)
class Strength:
    elo: int
    depth_cap: int       # never search deeper than this
    blunder_rate: float  # chance of playing a non-best move
    loss_window: int     # how many centipawns worse than best are allowed


def from_elo(elo):
    elo = max(MIN_ELO, min(MAX_ELO, elo))
    t = (elo - MIN_ELO) / (MAX_ELO - MIN_ELO)  # 0 = weakest, 1 = strongest
    return Strength(
        elo=elo,
        depth_cap=round(1 + t * 5),          # 1 .. 6 plies
        blunder_rate=0.6 - t * 0.58,         # 60% .. 2%
        loss_window=round(900 - t * 850),    # 9 pawns .. half a pawn
    )


def choose_move(scores, strength, rng):
    """Pick the move to play from [(score, move), ...] root scores.

    With no strength limit (or when the dice say no blunder) this is the
    best move. Otherwise a move within the Elo's loss window is picked,
    weighted towards the smallest losses so mistakes stay plausible.
    """
    ranked = sorted(scores, key=lambda item: item[0], reverse=True)
    best_score, best_move = ranked[0]

    if strength is None or rng.random() >= strength.blunder_rate:
        return best_score, best_move

    candidates = [(score, move) for score, move in ranked[1:]
                  if best_score - score <= strength.loss_window]
    if not candidates:
        return best_score, best_move

    weights = [1.0 / (1.0 + (best_score - score) / 100.0) for score, _ in candidates]
    return rng.choices(candidates, weights=weights, k=1)[0]
