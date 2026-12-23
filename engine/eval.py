"""Static position evaluation.

Scores are centipawns from the *side to move's* perspective, which is
what negamax expects. Internally everything is computed for White and
flipped at the end, so the piece-square tables only need to describe one
orientation.

Material + piece-square tables (Michniewski's "simplified evaluation
function") is the cheapest evaluation that still plays coherent chess:
the PSTs reward development, central pawns and a castled king without
any search-time cost. The bishop pair gets a small bonus because two
bishops cover both colour complexes.
"""

from .core import (
    WHITE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, BOARD_SQUARES, make_square,
)
from . import nnue

MATERIAL = {PAWN: 100, KNIGHT: 320, BISHOP: 330, ROOK: 500, QUEEN: 900, KING: 0}

BISHOP_PAIR_BONUS = 30
TEMPO_BONUS = 10


def material_value(piece):
    return MATERIAL[piece.upper()]


def _table(rows):
    """Expand 8 rows of 8 values (rank 8 first, as usually published)
    into a 128-square lookup indexed by 0x88 square."""
    table = [0] * 128
    for r, row in enumerate(rows):
        for f, value in enumerate(row):
            table[make_square(f, 7 - r)] = value
    return table


PAWN_TABLE = _table([
    [0, 0, 0, 0, 0, 0, 0, 0],
    [50, 50, 50, 50, 50, 50, 50, 50],
    [10, 10, 20, 30, 30, 20, 10, 10],
    [5, 5, 10, 25, 25, 10, 5, 5],
    [0, 0, 0, 20, 20, 0, 0, 0],
    [5, -5, -10, 0, 0, -10, -5, 5],
    [5, 10, 10, -20, -20, 10, 10, 5],
    [0, 0, 0, 0, 0, 0, 0, 0],
])

KNIGHT_TABLE = _table([
    [-50, -40, -30, -30, -30, -30, -40, -50],
    [-40, -20, 0, 0, 0, 0, -20, -40],
    [-30, 0, 10, 15, 15, 10, 0, -30],
    [-30, 5, 15, 20, 20, 15, 5, -30],
    [-30, 0, 15, 20, 20, 15, 0, -30],
    [-30, 5, 10, 15, 15, 10, 5, -30],
    [-40, -20, 0, 5, 5, 0, -20, -40],
    [-50, -40, -30, -30, -30, -30, -40, -50],
])

BISHOP_TABLE = _table([
    [-20, -10, -10, -10, -10, -10, -10, -20],
    [-10, 0, 0, 0, 0, 0, 0, -10],
    [-10, 0, 5, 10, 10, 5, 0, -10],
    [-10, 5, 5, 10, 10, 5, 5, -10],
    [-10, 0, 10, 10, 10, 10, 0, -10],
    [-10, 10, 10, 10, 10, 10, 10, -10],
    [-10, 5, 0, 0, 0, 0, 5, -10],
    [-20, -10, -10, -10, -10, -10, -10, -20],
])

ROOK_TABLE = _table([
    [0, 0, 0, 0, 0, 0, 0, 0],
    [5, 10, 10, 10, 10, 10, 10, 5],
    [-5, 0, 0, 0, 0, 0, 0, -5],
    [-5, 0, 0, 0, 0, 0, 0, -5],
    [-5, 0, 0, 0, 0, 0, 0, -5],
    [-5, 0, 0, 0, 0, 0, 0, -5],
    [-5, 0, 0, 0, 0, 0, 0, -5],
    [0, 0, 0, 5, 5, 0, 0, 0],
])

QUEEN_TABLE = _table([
    [-20, -10, -10, -5, -5, -10, -10, -20],
    [-10, 0, 0, 0, 0, 0, 0, -10],
    [-10, 0, 5, 5, 5, 5, 0, -10],
    [-5, 0, 5, 5, 5, 5, 0, -5],
    [0, 0, 5, 5, 5, 5, 0, -5],
    [-10, 5, 5, 5, 5, 5, 0, -10],
    [-10, 0, 5, 0, 0, 0, 0, -10],
    [-20, -10, -10, -5, -5, -10, -10, -20],
])

KING_TABLE = _table([
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-20, -30, -30, -40, -40, -30, -30, -20],
    [-10, -20, -20, -20, -20, -20, -20, -10],
    [20, 20, 0, 0, 0, 0, 20, 20],
    [20, 30, 10, 0, 0, 10, 30, 20],
])

TABLES = {
    PAWN: PAWN_TABLE,
    KNIGHT: KNIGHT_TABLE,
    BISHOP: BISHOP_TABLE,
    ROOK: ROOK_TABLE,
    QUEEN: QUEEN_TABLE,
    KING: KING_TABLE,
}


def evaluate(board):
    """Static score from the side to move's perspective, in centipawns.

    Uses the loaded NNUE when there is one, otherwise falls back to the
    hand-written evaluation below.
    """
    nnue_score = nnue.evaluate(board)
    if nnue_score is not None:
        return nnue_score
    return handcrafted_evaluate(board)


def handcrafted_evaluate(board):
    white_score = 0
    bishops = {WHITE: 0, 1: 0}

    squares = board.squares
    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is None:
            continue
        kind = piece.upper()
        if piece.isupper():
            white_score += MATERIAL[kind] + TABLES[kind][sq]
            if kind == BISHOP:
                bishops[WHITE] += 1
        else:
            # Mirror the square vertically so Black reuses White's tables.
            white_score -= MATERIAL[kind] + TABLES[kind][sq ^ 0x70]
            if kind == BISHOP:
                bishops[1] += 1

    if bishops[WHITE] >= 2:
        white_score += BISHOP_PAIR_BONUS
    if bishops[1] >= 2:
        white_score -= BISHOP_PAIR_BONUS

    # Small bonus for having the move.
    white_score += TEMPO_BONUS if board.side_to_move == WHITE else -TEMPO_BONUS

    return white_score if board.side_to_move == WHITE else -white_score
