"""Post-game review: turn a mistake journal into lessons and drills.

The live coach journals every mistake with the position, the move played
and the engine's best move. This module closes the improvement loop:

1. ``build_review`` classifies each journaled mistake (a quality tier and
   a teaching theme) and writes a one-line lesson per mistake.
2. ``summarize`` rolls the plan up into counts and practice tips.
3. ``run_drills`` walks the player through the positions interactively,
   scoring answers against the engine's best move.

Everything is deterministic and dependency-free. The engine's own
``parse_move`` handles UCI input; ``parse_friendly_move`` adds a short
hand form ("Nf3", "e4") so drill answers stay quick to type.
"""

import re
from dataclasses import dataclass

from engine.attacks import is_square_attacked
from engine.board import Board
from engine.core import (
    WHITE, BLACK, CAPTURE, CASTLE_KINGSIDE, CASTLE_QUEENSIDE,
    PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, BOARD_SQUARES,
    parse_square, piece_color, rank_of, square_name,
)
from engine.eval import material_value
from engine.movegen import generate_legal_moves
from engine.uci import parse_move

# Quality tiers by centipawn loss. The mistake/blunder boundaries line up
# with the live coach's thresholds (100 / 300).
BEST_MAX = 30
GOOD_MAX = 70
INACCURACY_MAX = 100
MISTAKE_MAX = 300

QUALITY_BEST = "best"
QUALITY_GOOD = "good"
QUALITY_INACCURACY = "inaccuracy"
QUALITY_MISTAKE = "mistake"
QUALITY_BLUNDER = "blunder"
QUALITY_UNKNOWN = "unknown"

# Teaching themes, checked in priority order against the engine's best move.
THEME_FORK = "fork"
THEME_HANGING = "hanging piece"
THEME_CAPTURE = "missed capture"
THEME_CHECK = "missed check"
THEME_KING_SAFETY = "king safety"
THEME_DEVELOPMENT = "development"
THEME_MATERIAL = "material"
THEME_POSITIONING = "positioning"

LESSONS = {
    THEME_FORK: "Watch for double attacks: one piece hitting two targets wins material.",
    THEME_HANGING: "Blunder check before moving: make sure no piece is left undefended.",
    THEME_CAPTURE: "Scan for captures first: the best move wins material.",
    THEME_CHECK: "Checks force replies: the best move gives check.",
    THEME_KING_SAFETY: "Keep your king safe: the best move castles.",
    THEME_DEVELOPMENT: "Develop your pieces: the best move brings one into the game.",
    THEME_MATERIAL: "Count attackers and defenders: the best move keeps material.",
    THEME_POSITIONING: "Improve your worst-placed piece: the best move does that.",
}

_PIECE_NAMES = {
    PAWN: "pawn", KNIGHT: "knight", BISHOP: "bishop",
    ROOK: "rook", QUEEN: "queen", KING: "king",
}

# Short-hand drill answers: optional piece, optional 'x', destination,
# optional promotion (=q, =n, ...).
_FRIENDLY = re.compile(r"^([nbrqk])?x?([a-h][1-8])(?:=([nbrqk]))?$")


def classify_quality(loss):
    """Map a centipawn loss onto a coaching quality tier."""
    if loss < BEST_MAX:
        return QUALITY_BEST
    if loss < GOOD_MAX:
        return QUALITY_GOOD
    if loss < INACCURACY_MAX:
        return QUALITY_INACCURACY
    if loss < MISTAKE_MAX:
        return QUALITY_MISTAKE
    return QUALITY_BLUNDER


def _is_capture(board, move):
    return bool(move.flags & CAPTURE) or board.squares[move.to_sq] is not None


def _gives_check(board, move):
    board.make_move(move)
    check = board.in_check(board.side_to_move)
    board.unmake_move()
    return check


def _is_development(board, move):
    """A minor/major piece stepping off its back rank."""
    piece = board.squares[move.from_sq]
    if piece is None or piece.upper() not in (KNIGHT, BISHOP, ROOK, QUEEN):
        return False
    back_rank = 0 if piece_color(piece) == WHITE else 7
    return rank_of(move.from_sq) == back_rank


def _high_value_targets(board, move, mover_color):
    """Enemy squares attacked by the piece that just landed on move.to_sq."""
    enemy = BLACK if mover_color == WHITE else WHITE
    piece = board.squares[move.to_sq]
    if piece is None:
        return []
    attacker_val = material_value(piece)
    targets = []
    # Check squares reachable by the moved piece directly (capture moves).
    board.side_to_move = mover_color
    try:
        for reply in generate_legal_moves(board):
            if reply.from_sq != move.to_sq:
                continue
            target = board.squares[reply.to_sq]
            if target is None or piece_color(target) != enemy:
                continue
            target_val = material_value(target)
            defended = is_square_attacked(board, reply.to_sq, enemy)
            if target.upper() == KING or target_val > attacker_val or not defended:
                targets.append(reply.to_sq)
    finally:
        board.side_to_move = enemy
    return targets


def _creates_fork(board, move):
    """True if making ``move`` attacks two or more valuable/undefended enemy pieces."""
    mover = board.side_to_move
    board.make_move(move)
    try:
        targets = _high_value_targets(board, move, mover)
        return len(targets) >= 2
    finally:
        board.unmake_move()


def _leaves_piece_hanging(board, move):
    """Square of a moved piece left attacked and undefended (or worse trade), else None."""
    mover = board.side_to_move
    enemy = BLACK if mover == WHITE else WHITE
    board.make_move(move)
    try:
        piece = board.squares[move.to_sq]
        if piece is None or piece.upper() == KING:
            return None
        attacked = is_square_attacked(board, move.to_sq, enemy)
        if not attacked:
            return None
        defended = is_square_attacked(board, move.to_sq, mover)
        if not defended:
            return move.to_sq
        # Check if a cheaper enemy piece attacks it.
        my_val = material_value(piece)
        for reply in generate_legal_moves(board):
            if reply.to_sq == move.to_sq:
                att = board.squares[reply.from_sq]
                if att is not None and material_value(att) < my_val:
                    return move.to_sq
        return None
    finally:
        board.unmake_move()


def explain_mistake(board, played, best, loss=0):
    """Short human explanation of why ``played`` was worse than ``best``.

    Works for both player mistakes and deliberate engine mistakes (when
    strength limiting is active).
    """
    if played is None or best is None:
        return ""
    if str(played) == str(best):
        return f"{played} was the engine's top choice."

    if _creates_fork(board, best):
        piece = board.squares[best.from_sq]
        name = _PIECE_NAMES.get(piece.upper(), "piece") if piece else "piece"
        return f"Missed a {name} fork with {best} ({loss / 100:.1f} pawns)."

    hung = _leaves_piece_hanging(board, played)
    if hung is not None and loss >= INACCURACY_MAX:
        piece = board.squares[played.from_sq]
        name = _PIECE_NAMES.get(piece.upper(), "piece") if piece else "piece"
        return (f"{played} leaves the {name} on {square_name(hung)} vulnerable "
                f"(-{loss / 100:.1f} pawns). Better: {best}.")

    # Check if played allows an immediate opponent fork.
    board.make_move(played)
    opp_fork = None
    try:
        for reply in generate_legal_moves(board):
            if _creates_fork(board, reply):
                opp_fork = reply
                break
    finally:
        board.unmake_move()
    if opp_fork is not None and loss >= INACCURACY_MAX:
        return (f"{played} allows a fork ({opp_fork}) costing ~{loss / 100:.1f} pawns. "
                f"Better: {best}.")

    theme = classify_theme(board, played, best, loss)
    if loss >= MISTAKE_MAX:
        return f"Blunder ({theme}): {played} loses {loss / 100:.1f} pawns. {best} -- {LESSONS[theme]}"
    if loss >= INACCURACY_MAX:
        return f"Inaccuracy ({theme}): {played} loses {loss / 100:.1f} pawns. {best} -- {LESSONS[theme]}"
    return f"{played} is slightly off ({loss / 100:.1f} pawns). Prefer {best}."


def classify_theme(board, played, best, loss=0):
    """The teaching theme of the gap between the played and best move.

    Priority: what the best move *does* that the played move did not --
    fork, capture, check, castling, development -- hanging piece / material
    fallback for big losses, then plain positioning.
    """
    best_capture = _is_capture(board, best)
    played_capture = _is_capture(board, played)
    best_check = _gives_check(board, best)
    played_check = _gives_check(board, played)

    if _creates_fork(board, best) and not _creates_fork(board, played):
        return THEME_FORK
    if _leaves_piece_hanging(board, played) is not None and loss >= INACCURACY_MAX:
        return THEME_HANGING
    if best_capture and not played_capture:
        return THEME_CAPTURE
    if best_check and not played_check:
        return THEME_CHECK
    if (best.flags & (CASTLE_KINGSIDE | CASTLE_QUEENSIDE)
            and not played.flags & (CASTLE_KINGSIDE | CASTLE_QUEENSIDE)):
        return THEME_KING_SAFETY
    if _is_development(board, best) and not _is_development(board, played):
        return THEME_DEVELOPMENT
    if loss >= MISTAKE_MAX:
        return THEME_MATERIAL
    return THEME_POSITIONING


@dataclass(frozen=True)
class ReviewEntry:
    fen: str
    played: str        # UCI move actually played
    best: str          # UCI engine best move
    loss: int          # centipawns given up
    quality: str
    theme: str
    lesson: str


def build_review(entries):
    """Turn journal dicts into a review plan of classified mistakes."""
    plan = []
    for entry in entries:
        fen = entry.get("fen", Board.START_FEN)
        played_text = entry.get("played", "")
        best_text = entry.get("best", "")
        loss = int(entry.get("loss", 0))

        board = Board(fen)
        played = parse_move(board, played_text)
        best = parse_move(board, best_text)

        if played is None or best is None:
            side = "White" if board.side_to_move == WHITE else "Black"
            suggestion = (f" The engine suggests {best_text}." if best_text else "")
            plan.append(ReviewEntry(
                fen, played_text, best_text, loss,
                QUALITY_UNKNOWN, "unknown",
                f"Replay this position and find a good move for {side}.{suggestion}",
            ))
            continue

        quality = classify_quality(loss)
        theme = classify_theme(board, played, best, loss)
        plan.append(ReviewEntry(
            fen, str(played), str(best), loss,
            quality, theme, f"{best} -- {LESSONS[theme]}",
        ))
    return plan


def summarize(plan):
    """Roll a review plan up into counts and practice tips."""
    quality = {}
    themes = {}
    for entry in plan:
        quality[entry.quality] = quality.get(entry.quality, 0) + 1
        themes[entry.theme] = themes.get(entry.theme, 0) + 1

    top = sorted(themes.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    tips = [f"Work on {theme}: {LESSONS[theme]}"
            for theme, _ in top if theme in LESSONS]
    return {"count": len(plan), "quality": quality, "themes": themes, "tips": tips}


def parse_friendly_move(board, text):
    """Parse a drill answer: UCI ('e2e4') or short-hand ('Nf3', 'e4')."""
    text = text.strip().lower().replace(" ", "")
    if not text:
        return None

    move = parse_move(board, text)
    if move is not None:
        return move

    match = _FRIENDLY.match(text)
    if not match:
        return None
    piece, dest, promo = match.groups()
    promo = promo.upper() if promo else None
    to_sq = parse_square(dest)

    candidates = [
        m for m in generate_legal_moves(board)
        if m.to_sq == to_sq
        and (promo is None or m.promo == promo)
        and (piece is None or board.squares[m.from_sq].upper() == piece.upper())
    ]
    return candidates[0] if candidates else None


def run_drills(plan, ask=input, say=print):
    """Interactive drill: present each position, score the answer.

    ``ask`` and ``say`` are injectable so tests can drive the loop
    without a terminal. Returns the number of correct answers.
    """
    score = 0
    total = len(plan)
    for index, entry in enumerate(plan, 1):
        board = Board(entry.fen)
        side = "White" if board.side_to_move == WHITE else "Black"
        say(f"Drill {index}/{total}  ({side} to move)")
        say(str(board))
        say(f"Your move? (e.g. {entry.best} or 'Nf3')")

        answer = ask("> ")
        move = parse_friendly_move(board, answer)
        if move is None:
            say(f"'{answer}' is not legal here. The engine suggests "
                f"{entry.best}: {entry.lesson}")
        elif str(move) == entry.best:
            score += 1
            say(f"Correct! {entry.best} -- {entry.lesson}")
        else:
            say(f"Not quite. Best was {entry.best}: {entry.lesson}")

    say(f"Score: {score}/{total}")
    return score