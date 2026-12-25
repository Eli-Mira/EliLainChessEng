"""Pseudo-legal move generation, capture-only generation, and legality filter."""

from .core import (
    WHITE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, BOARD_SQUARES,
    CAPTURE, DOUBLE_PUSH, EN_PASSANT, CASTLE_KINGSIDE, CASTLE_QUEENSIDE,
    PROMOTION, CASTLE_WK, CASTLE_WQ, CASTLE_BK, CASTLE_BQ,
    Move,
)
from .attacks import (
    KNIGHT_OFFSETS, BISHOP_OFFSETS, ROOK_OFFSETS, KING_OFFSETS,
    is_square_attacked,
)

# Order matters only for how moves appear in perft divide output;
# queen first is conventional.
PROMOTION_PIECES = (QUEEN, ROOK, BISHOP, KNIGHT)
_WHITE_PIECES = frozenset("PNBRQK")
_BLACK_PIECES = frozenset("pnbrqk")


def generate_legal_moves(board):
    """All legal moves for the side to move."""
    legal = []
    mover = board.side_to_move
    make = board.make_move
    unmake = board.unmake_move
    in_check = board.in_check
    for move in generate_pseudo_legal_moves(board):
        make(move)
        ok = not in_check(mover)
        unmake()
        if ok:
            legal.append(move)
    return legal


def generate_captures(board):
    """All legal captures and promotions (fast path for quiescence search)."""
    legal = []
    mover = board.side_to_move
    make = board.make_move
    unmake = board.unmake_move
    in_check = board.in_check
    for move in _generate_pseudo_captures(board):
        make(move)
        ok = not in_check(mover)
        unmake()
        if ok:
            legal.append(move)
    return legal


def generate_pseudo_legal_moves(board):
    moves = []
    append = moves.append
    side = board.side_to_move
    squares = board.squares
    is_white = side == WHITE
    friendly = _WHITE_PIECES if is_white else _BLACK_PIECES
    enemy = _BLACK_PIECES if is_white else _WHITE_PIECES
    direction = 16 if is_white else -16
    start_rank = 1 if is_white else 6
    promo_rank = 7 if is_white else 0
    ep_sq = board.ep_square
    enemy_pawn = "p" if is_white else "P"

    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is None or piece not in friendly:
            continue

        if piece == "P" or piece == "p":
            one = sq + direction
            if not (one & 0x88) and squares[one] is None:
                if (one >> 4) == promo_rank:
                    for promo in PROMOTION_PIECES:
                        append(Move(sq, one, promo, PROMOTION))
                else:
                    append(Move(sq, one))
                two = one + direction
                if (sq >> 4) == start_rank and squares[two] is None:
                    append(Move(sq, two, None, DOUBLE_PUSH))

            for target in (one - 1, one + 1):
                if target & 0x88:
                    continue
                if target == ep_sq and squares[target] is None:
                    if squares[target - direction] == enemy_pawn:
                        append(Move(sq, target, None, CAPTURE | EN_PASSANT))
                    continue
                victim = squares[target]
                if victim is not None and victim in enemy:
                    if (target >> 4) == promo_rank:
                        for promo in PROMOTION_PIECES:
                            append(Move(sq, target, promo, CAPTURE | PROMOTION))
                    else:
                        append(Move(sq, target, None, CAPTURE))

        elif piece == "N" or piece == "n":
            for offset in KNIGHT_OFFSETS:
                target = sq + offset
                if target & 0x88:
                    continue
                victim = squares[target]
                if victim is None:
                    append(Move(sq, target))
                elif victim in enemy:
                    append(Move(sq, target, None, CAPTURE))

        elif piece == "B" or piece == "b":
            for offset in BISHOP_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is None:
                        append(Move(sq, target))
                    else:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        elif piece == "R" or piece == "r":
            for offset in ROOK_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is None:
                        append(Move(sq, target))
                    else:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        elif piece == "Q" or piece == "q":
            for offset in KING_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is None:
                        append(Move(sq, target))
                    else:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        else:  # KING
            for offset in KING_OFFSETS:
                target = sq + offset
                if target & 0x88:
                    continue
                victim = squares[target]
                if victim is None:
                    append(Move(sq, target))
                elif victim in enemy:
                    append(Move(sq, target, None, CAPTURE))
            _castle_moves(board, sq, side, moves)

    return moves


def _generate_pseudo_captures(board):
    """Captures, en-passant, and promotions only (for quiescence search)."""
    moves = []
    append = moves.append
    side = board.side_to_move
    squares = board.squares
    is_white = side == WHITE
    friendly = _WHITE_PIECES if is_white else _BLACK_PIECES
    enemy = _BLACK_PIECES if is_white else _WHITE_PIECES
    direction = 16 if is_white else -16
    promo_rank = 7 if is_white else 0
    ep_sq = board.ep_square
    enemy_pawn = "p" if is_white else "P"

    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is None or piece not in friendly:
            continue

        if piece == "P" or piece == "p":
            one = sq + direction
            if not (one & 0x88) and squares[one] is None and (one >> 4) == promo_rank:
                for promo in PROMOTION_PIECES:
                    append(Move(sq, one, promo, PROMOTION))

            for target in (one - 1, one + 1):
                if target & 0x88:
                    continue
                if target == ep_sq and squares[target] is None:
                    if squares[target - direction] == enemy_pawn:
                        append(Move(sq, target, None, CAPTURE | EN_PASSANT))
                    continue
                victim = squares[target]
                if victim is not None and victim in enemy:
                    if (target >> 4) == promo_rank:
                        for promo in PROMOTION_PIECES:
                            append(Move(sq, target, promo, CAPTURE | PROMOTION))
                    else:
                        append(Move(sq, target, None, CAPTURE))

        elif piece == "N" or piece == "n":
            for offset in KNIGHT_OFFSETS:
                target = sq + offset
                if not (target & 0x88):
                    victim = squares[target]
                    if victim is not None and victim in enemy:
                        append(Move(sq, target, None, CAPTURE))

        elif piece == "B" or piece == "b":
            for offset in BISHOP_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is not None:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        elif piece == "R" or piece == "r":
            for offset in ROOK_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is not None:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        elif piece == "Q" or piece == "q":
            for offset in KING_OFFSETS:
                target = sq + offset
                while not (target & 0x88):
                    victim = squares[target]
                    if victim is not None:
                        if victim in enemy:
                            append(Move(sq, target, None, CAPTURE))
                        break
                    target += offset

        else:  # KING
            for offset in KING_OFFSETS:
                target = sq + offset
                if not (target & 0x88):
                    victim = squares[target]
                    if victim is not None and victim in enemy:
                        append(Move(sq, target, None, CAPTURE))

    return moves


def _castle_moves(board, sq, side, moves):
    if board.in_check(side):
        return

    base = 0 if side == WHITE else 112
    if sq != base + 4:
        return
    enemy = side ^ 1
    squares = board.squares
    castling = board.castling

    kingside = CASTLE_WK if side == WHITE else CASTLE_BK
    if (castling & kingside
            and squares[base + 5] is None and squares[base + 6] is None
            and not is_square_attacked(board, base + 5, enemy)
            and not is_square_attacked(board, base + 6, enemy)):
        moves.append(Move(sq, base + 6, None, CASTLE_KINGSIDE))

    queenside = CASTLE_WQ if side == WHITE else CASTLE_BQ
    if (castling & queenside
            and squares[base + 1] is None and squares[base + 2] is None
            and squares[base + 3] is None
            and not is_square_attacked(board, base + 3, enemy)
            and not is_square_attacked(board, base + 2, enemy)):
        moves.append(Move(sq, base + 2, None, CASTLE_QUEENSIDE))
