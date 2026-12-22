"""One coaching cycle: screen -> FEN -> engine -> overlay + voice.

Kept as a plain function so it runs headless in tests (file input,
printed tips) and can be driven by a live capture loop later.
"""

from dataclasses import dataclass

from engine.board import Board
from engine.core import Move
from engine.search import MATE, MATE_THRESHOLD, search

from .overlay.overlay import Arrow
from .screen_reader.recognize import recognize
from .voice.tips import MoveContext, generate_tip


@dataclass(frozen=True)
class Coaching:
    fen: str
    best_move: Move | None
    score: int
    mate_in: int | None
    tip: str


def mate_in_from_score(score):
    """Convert a search mate score into signed moves-to-mate, else None."""
    if score >= MATE_THRESHOLD:
        return (MATE - score + 1) // 2
    if score <= -MATE_THRESHOLD:
        return -((MATE + score + 1) // 2)
    return None


def coach(image, templates, flipped=False, side_to_move="w", castling="-",
          depth=3, overlay=None, speaker=None, rewriter=None):
    recognition = recognize(image, templates, flipped=flipped,
                            side_to_move=side_to_move, castling=castling)
    result = search(Board(recognition.fen), max_depth=depth)
    mate_in = mate_in_from_score(result.score)

    context = MoveContext(
        fen=recognition.fen,
        best_move=str(result.best_move) if result.best_move else "(none)",
        score=result.score,
        mate_in=mate_in,
    )
    tip = generate_tip(context, rewriter)

    if overlay is not None and result.best_move is not None:
        overlay.set_arrows(
            [Arrow(result.best_move.from_sq, result.best_move.to_sq)])
    if speaker is not None:
        speaker(tip)

    return Coaching(recognition.fen, result.best_move, result.score, mate_in, tip)
