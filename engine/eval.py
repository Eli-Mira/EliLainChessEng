"""Static position evaluation with tapered endgame & positional heuristics.

Scores are centipawns from the *side to move's* perspective (negamax).
Includes:
- Material + piece-square tables (middlegame & endgame king tables)
- Bishop pair + tempo bonuses
- Passed pawn bonus (scaled by rank)
- Doubled / isolated pawn penalties
- Rook on open / semi-open file bonus
- Endgame mop-up evaluation (drives the losing king to the corner and
  brings the winning king closer so KQK / KRK convert cleanly)
"""

from .core import (
    WHITE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, BOARD_SQUARES, make_square,
)
from . import nnue

MATERIAL = {PAWN: 100, KNIGHT: 320, BISHOP: 330, ROOK: 500, QUEEN: 900, KING: 0}
PHASE_WEIGHT = {PAWN: 0, KNIGHT: 1, BISHOP: 1, ROOK: 2, QUEEN: 4, KING: 0}
MAX_PHASE = 24  # 4 minors + 4 rooks + 2 queens

BISHOP_PAIR_BONUS = 35
TEMPO_BONUS = 10
PASSED_PAWN_BONUS = (0, 10, 20, 35, 60, 100, 160, 0)
DOUBLED_PAWN_PENALTY = 15
ISOLATED_PAWN_PENALTY = 12
ROOK_OPEN_FILE_BONUS = 22
ROOK_SEMI_OPEN_BONUS = 11


def material_value(piece):
    return MATERIAL[piece.upper()]


def _table(rows):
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

KING_MG_TABLE = _table([
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-30, -40, -40, -50, -50, -40, -40, -30],
    [-20, -30, -30, -40, -40, -30, -30, -20],
    [-10, -20, -20, -20, -20, -20, -20, -10],
    [20, 20, 0, 0, 0, 0, 20, 20],
    [20, 30, 10, 0, 0, 10, 30, 20],
])

KING_EG_TABLE = _table([
    [-50, -40, -30, -20, -20, -30, -40, -50],
    [-30, -20, -10, 0, 0, -10, -20, -30],
    [-30, -10, 20, 30, 30, 20, -10, -30],
    [-30, -10, 30, 40, 40, 30, -10, -30],
    [-30, -10, 30, 40, 40, 30, -10, -30],
    [-30, -10, 20, 30, 30, 20, -10, -30],
    [-30, -30, 0, 0, 0, 0, -30, -30],
    [-50, -30, -30, -30, -30, -30, -30, -50],
])

TABLES = {
    PAWN: PAWN_TABLE,
    KNIGHT: KNIGHT_TABLE,
    BISHOP: BISHOP_TABLE,
    ROOK: ROOK_TABLE,
    QUEEN: QUEEN_TABLE,
    KING: KING_MG_TABLE,
}

# Precomputed signed material + PST tables indexed by piece char directly.
_SCORE_TABLE = {}
for _k, _tbl in TABLES.items():
    if _k == KING:
        continue
    _mat = MATERIAL[_k]
    _SCORE_TABLE[_k] = tuple(_mat + v for v in _tbl)
    _SCORE_TABLE[_k.lower()] = tuple(-(_mat + _tbl[sq ^ 0x70]) for sq in range(128))


def _mop_up(winner_sq, loser_sq):
    """Encourage driving the losing king to a corner and closing distance."""
    lr, lf = loser_sq >> 4, loser_sq & 7
    wr, wf = winner_sq >> 4, winner_sq & 7
    # Distance of losing king from center (higher = closer to corner).
    center_dist = max(3 - lf, lf - 4) + max(3 - lr, lr - 4)
    # Distance between the two kings (lower = closer together).
    king_dist = abs(wf - lf) + abs(wr - lr)
    return 10 * center_dist + 4 * (14 - king_dist)


def evaluate(board):
    """Static score from the side to move's perspective, in centipawns."""
    nnue_score = nnue.evaluate(board)
    if nnue_score is not None:
        return nnue_score
    return handcrafted_evaluate(board)


def handcrafted_evaluate(board):
    white_score = 0
    white_bishops = 0
    black_bishops = 0
    white_mat = 0
    black_mat = 0
    phase = 0

    w_pawns_file = [0] * 8
    b_pawns_file = [0] * 8
    w_pawn_max_rank = [-1] * 8
    b_pawn_min_rank = [8] * 8
    w_pawns = []
    b_pawns = []
    w_rooks = []
    b_rooks = []

    squares = board.squares
    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is None:
            continue
        if piece == "K" or piece == "k":
            continue
        white_score += _SCORE_TABLE[piece][sq]
        if piece == "P":
            f, r = sq & 7, sq >> 4
            w_pawns_file[f] += 1
            if r > w_pawn_max_rank[f]:
                w_pawn_max_rank[f] = r
            w_pawns.append((f, r))
            white_mat += 100
        elif piece == "p":
            f, r = sq & 7, sq >> 4
            b_pawns_file[f] += 1
            if r < b_pawn_min_rank[f]:
                b_pawn_min_rank[f] = r
            b_pawns.append((f, r))
            black_mat += 100
        elif piece == "B":
            white_bishops += 1
            white_mat += 330
            phase += 1
        elif piece == "b":
            black_bishops += 1
            black_mat += 330
            phase += 1
        elif piece == "N":
            white_mat += 320
            phase += 1
        elif piece == "n":
            black_mat += 320
            phase += 1
        elif piece == "R":
            w_rooks.append(sq & 7)
            white_mat += 500
            phase += 2
        elif piece == "r":
            b_rooks.append(sq & 7)
            black_mat += 500
            phase += 2
        elif piece == "Q":
            white_mat += 900
            phase += 4
        elif piece == "q":
            black_mat += 900
            phase += 4

    # Tapered king safety (MG) vs king centralization (EG).
    mg_w = min(phase, MAX_PHASE)
    eg_w = MAX_PHASE - mg_w
    wk = board.king_sq[0]
    bk = board.king_sq[1]
    white_score += (KING_MG_TABLE[wk] * mg_w + KING_EG_TABLE[wk] * eg_w) // MAX_PHASE
    white_score -= (KING_MG_TABLE[bk ^ 0x70] * mg_w + KING_EG_TABLE[bk ^ 0x70] * eg_w) // MAX_PHASE

    if white_bishops >= 2:
        white_score += BISHOP_PAIR_BONUS
    if black_bishops >= 2:
        white_score -= BISHOP_PAIR_BONUS

    # Pawn structure: doubled, isolated, passed.
    for f in range(8):
        if w_pawns_file[f] > 1:
            white_score -= DOUBLED_PAWN_PENALTY * (w_pawns_file[f] - 1)
        if b_pawns_file[f] > 1:
            white_score += DOUBLED_PAWN_PENALTY * (b_pawns_file[f] - 1)
        if w_pawns_file[f]:
            left = w_pawns_file[f - 1] if f > 0 else 0
            right = w_pawns_file[f + 1] if f < 7 else 0
            if not left and not right:
                white_score -= ISOLATED_PAWN_PENALTY
        if b_pawns_file[f]:
            left = b_pawns_file[f - 1] if f > 0 else 0
            right = b_pawns_file[f + 1] if f < 7 else 0
            if not left and not right:
                white_score += ISOLATED_PAWN_PENALTY

    for f, r in w_pawns:
        blocked = False
        for df in (f - 1, f, f + 1):
            if 0 <= df < 8 and b_pawn_min_rank[df] < 8 and b_pawn_min_rank[df] > r:
                blocked = True
                break
        if not blocked:
            white_score += PASSED_PAWN_BONUS[r]

    for f, r in b_pawns:
        blocked = False
        for df in (f - 1, f, f + 1):
            if 0 <= df < 8 and w_pawn_max_rank[df] >= 0 and w_pawn_max_rank[df] < r:
                blocked = True
                break
        if not blocked:
            white_score -= PASSED_PAWN_BONUS[7 - r]

    # Rooks on open / semi-open files.
    for f in w_rooks:
        if w_pawns_file[f] == 0:
            white_score += ROOK_OPEN_FILE_BONUS if b_pawns_file[f] == 0 else ROOK_SEMI_OPEN_BONUS
    for f in b_rooks:
        if b_pawns_file[f] == 0:
            white_score -= ROOK_OPEN_FILE_BONUS if w_pawns_file[f] == 0 else ROOK_SEMI_OPEN_BONUS

    # Mop-up in clearly won endgames (e.g., KQK, KRK).
    if phase <= 6:
        if white_mat >= black_mat + 400 and black_mat <= 100:
            white_score += _mop_up(wk, bk)
        elif black_mat >= white_mat + 400 and white_mat <= 100:
            white_score -= _mop_up(bk, wk)

    white_score += TEMPO_BONUS if board.side_to_move == WHITE else -TEMPO_BONUS
    return white_score if board.side_to_move == WHITE else -white_score
