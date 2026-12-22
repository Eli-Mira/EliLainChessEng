"""Pseudo-legal move generation and the legality filter."""

from .core import (
    WHITE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, BOARD_SQUARES,
    CAPTURE, DOUBLE_PUSH, EN_PASSANT, CASTLE_KINGSIDE, CASTLE_QUEENSIDE,
    PROMOTION, CASTLE_WK, CASTLE_WQ, CASTLE_BK, CASTLE_BQ,
    Move, on_board, rank_of, piece_color,
)
from .attacks import (
    KNIGHT_OFFSETS, BISHOP_OFFSETS, ROOK_OFFSETS, KING_OFFSETS,
    is_square_attacked,
)

# Order matters only for how moves appear in perft divide output;
# queen first is conventional.
PROMOTION_PIECES = (QUEEN, ROOK, BISHOP, KNIGHT)


def generate_legal_moves(board):
    """All legal moves for the side to move.

    Phase 1 keeps correctness simple: generate pseudo-legal moves, then
    make each one and discard it if the mover's king is left in check.
    This is easy to trust (perft is the oracle) and covers pins, checks
    and en-passant discoveries for free. Pinned-piece masks and check
    evasion generation are later optimizations.
    """
    legal = []
    for move in generate_pseudo_legal_moves(board):
        mover = board.side_to_move
        board.make_move(move)
        ok = not board.in_check(mover)
        board.unmake_move()
        if ok:
            legal.append(move)
    return legal


def generate_pseudo_legal_moves(board):
    moves = []
    side = board.side_to_move
    squares = board.squares

    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is None or piece_color(piece) != side:
            continue

        kind = piece.upper()
        if kind == PAWN:
            _pawn_moves(board, sq, side, moves)
        elif kind == KNIGHT:
            _step_moves(board, sq, side, KNIGHT_OFFSETS, moves)
        elif kind == BISHOP:
            _slide_moves(board, sq, side, BISHOP_OFFSETS, moves)
        elif kind == ROOK:
            _slide_moves(board, sq, side, ROOK_OFFSETS, moves)
        elif kind == QUEEN:
            _slide_moves(board, sq, side, BISHOP_OFFSETS, moves)
            _slide_moves(board, sq, side, ROOK_OFFSETS, moves)
        else:  # KING
            _step_moves(board, sq, side, KING_OFFSETS, moves)
            _castle_moves(board, sq, side, moves)

    return moves


def _pawn_moves(board, sq, side, moves):
    direction = 16 if side == WHITE else -16
    start_rank = 1 if side == WHITE else 6
    promo_rank = 7 if side == WHITE else 0
    squares = board.squares

    one = sq + direction
    if on_board(one) and squares[one] is None:
        _add_pawn_move(moves, sq, one, promo_rank)
        two = one + direction
        if rank_of(sq) == start_rank and squares[two] is None:
            moves.append(Move(sq, two, None, DOUBLE_PUSH))

    for target in (sq + direction - 1, sq + direction + 1):
        if not on_board(target):
            continue
        # En passant: the target square is empty; the victim pawn sits
        # beside it and is removed by make_move. The victim must really be
        # an enemy pawn -- GUIs can send stale en-passant FEN fields.
        if target == board.ep_square and squares[target] is None:
            victim = squares[target - direction]
            if victim is not None and victim.upper() == PAWN and piece_color(victim) != side:
                moves.append(Move(sq, target, None, CAPTURE | EN_PASSANT))
            continue
        victim = squares[target]
        if victim is not None and piece_color(victim) != side:
            _add_pawn_move(moves, sq, target, promo_rank, CAPTURE)


def _add_pawn_move(moves, from_sq, to_sq, promo_rank, flags=0):
    if rank_of(to_sq) == promo_rank:
        for promo in PROMOTION_PIECES:
            moves.append(Move(from_sq, to_sq, promo, flags | PROMOTION))
    else:
        moves.append(Move(from_sq, to_sq, None, flags))


def _step_moves(board, sq, side, offsets, moves):
    squares = board.squares
    for offset in offsets:
        target = sq + offset
        if not on_board(target):
            continue
        victim = squares[target]
        if victim is None:
            moves.append(Move(sq, target))
        elif piece_color(victim) != side:
            moves.append(Move(sq, target, None, CAPTURE))


def _slide_moves(board, sq, side, offsets, moves):
    squares = board.squares
    for offset in offsets:
        target = sq + offset
        while on_board(target):
            victim = squares[target]
            if victim is None:
                moves.append(Move(sq, target))
            else:
                if piece_color(victim) != side:
                    moves.append(Move(sq, target, None, CAPTURE))
                break  # any piece blocks the rest of the ray
            target += offset


def _castle_moves(board, sq, side, moves):
    # The king must not be in check, and the squares it crosses and lands
    # on must be empty and unattacked. (On the queenside, the b-file square
    # only needs to be empty -- the king never crosses it.)
    if board.in_check(side):
        return

    base = 0 if side == WHITE else 112  # rank 1 / rank 8
    if sq != base + 4:  # king must stand on e1 / e8
        return
    enemy = side ^ 1
    squares = board.squares

    kingside = CASTLE_WK if side == WHITE else CASTLE_BK
    if (board.castling & kingside
            and squares[base + 5] is None and squares[base + 6] is None
            and not is_square_attacked(board, base + 5, enemy)
            and not is_square_attacked(board, base + 6, enemy)):
        moves.append(Move(sq, base + 6, None, CASTLE_KINGSIDE))

    queenside = CASTLE_WQ if side == WHITE else CASTLE_BQ
    if (board.castling & queenside
            and squares[base + 1] is None and squares[base + 2] is None
            and squares[base + 3] is None
            and not is_square_attacked(board, base + 3, enemy)
            and not is_square_attacked(board, base + 2, enemy)):
        moves.append(Move(sq, base + 2, None, CASTLE_QUEENSIDE))
