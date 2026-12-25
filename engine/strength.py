"""Strength limiting & engine behavior/personality modes.

Maps a target Elo (500-2800) and a behavior mode to search caps, mistake
rates, and candidate selection weights:
- ``normal``:     standard balanced play at the target Elo
- ``teacher``:    intentionally creates punishable mistakes and explains them
- ``aggressive``: prefers captures, checks, and sharper candidate moves
- ``solid``:      prefers safe, low-risk moves with reduced blunder chance
- ``punisher``:   full-accuracy play (zero deliberate blunders)
"""

from dataclasses import dataclass

MIN_ELO, MAX_ELO = 500, 2800

BEHAVIORS = ("normal", "teacher", "aggressive", "solid", "punisher")

ELO_PRESETS = (
    ("Beginner (600)", 600),
    ("Casual (900)", 900),
    ("Club (1200)", 1200),
    ("Intermediate (1500)", 1500),
    ("Strong (1900)", 1900),
    ("Master (2300)", 2300),
)


@dataclass(frozen=True)
class Strength:
    elo: int
    depth_cap: int       # never search deeper than this
    blunder_rate: float  # chance of playing a non-best move
    loss_window: int     # how many centipawns worse than best are allowed
    behavior: str = "normal"


def from_elo(elo, behavior="normal"):
    elo = max(MIN_ELO, min(MAX_ELO, int(elo)))
    behavior = (behavior or "normal").strip().lower()
    if behavior not in BEHAVIORS:
        behavior = "normal"

    t = (elo - MIN_ELO) / (MAX_ELO - MIN_ELO)  # 0 = weakest, 1 = strongest
    depth_cap = round(1 + t * 5)               # 1 .. 6 plies
    blunder_rate = 0.6 - t * 0.58              # 60% .. 2%
    loss_window = round(900 - t * 850)         # 9 pawns .. half a pawn

    if behavior == "teacher":
        # Deliberately give students learnable tactical chances (~55%..25%).
        blunder_rate = max(blunder_rate, 0.55 - t * 0.30)
        loss_window = max(loss_window, 220)
    elif behavior == "solid":
        blunder_rate *= 0.45
        loss_window = max(40, int(loss_window * 0.55))
    elif behavior == "aggressive":
        blunder_rate = min(0.75, blunder_rate * 1.15)
        loss_window = max(loss_window, 140)
    elif behavior == "punisher":
        depth_cap = 6
        blunder_rate = 0.0
        loss_window = 0

    return Strength(
        elo=elo,
        depth_cap=depth_cap,
        blunder_rate=blunder_rate,
        loss_window=loss_window,
        behavior=behavior,
    )


def choose_move(scores, strength, rng):
    """Pick the move to play from [(score, move), ...] root scores."""
    ranked = sorted(scores, key=lambda item: item[0], reverse=True)
    best_score, best_move = ranked[0]

    if strength is None or strength.blunder_rate <= 0.0 or rng.random() >= strength.blunder_rate:
        return best_score, best_move

    candidates = [(score, move) for score, move in ranked[1:]
                  if best_score - score <= strength.loss_window]
    if not candidates:
        return best_score, best_move

    if strength.behavior == "teacher":
        # Favor clear, learnable inaccuracies/blunders (0.8 - 4.0 pawns).
        weights = [
            2.0 if 80 <= (best_score - score) <= 400 else 0.7
            for score, _ in candidates
        ]
    elif strength.behavior == "aggressive":
        # Favor sharper/forcing moves (captures/promotions carry flag bits).
        weights = [
            (1.6 if (move.flags & 0x0D) else 0.8) / (1.0 + (best_score - score) / 150.0)
            for score, move in candidates
        ]
    else:
        weights = [1.0 / (1.0 + (best_score - score) / 100.0) for score, _ in candidates]

    return rng.choices(candidates, weights=weights, k=1)[0]
