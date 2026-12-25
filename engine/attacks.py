"""Attack detection on the 0x88 mailbox (hot-path optimized).

``is_square_attacked`` checks the cheapest attackers first (pawns,
knights, king) before sliding rays, using direct character checks and
bitmask bounds (``sq & 0x88``) to avoid helper call overhead.
"""

from .core import WHITE

KNIGHT_OFFSETS = (33, 31, 18, 14, -33, -31, -18, -14)
BISHOP_OFFSETS = (17, 15, -17, -15)
ROOK_OFFSETS = (16, 1, -16, -1)
KING_OFFSETS = (17, 16, 15, 1, -1, -15, -16, -17)


def is_square_attacked(board, sq, by_color):
    squares = board.squares

    if by_color == WHITE:
        t = sq - 15
        if not (t & 0x88) and squares[t] == "P":
            return True
        t = sq - 17
        if not (t & 0x88) and squares[t] == "P":
            return True
        n, k, b, r, q = "N", "K", "B", "R", "Q"
    else:
        t = sq + 15
        if not (t & 0x88) and squares[t] == "p":
            return True
        t = sq + 17
        if not (t & 0x88) and squares[t] == "p":
            return True
        n, k, b, r, q = "n", "k", "b", "r", "q"

    for offset in KNIGHT_OFFSETS:
        t = sq + offset
        if not (t & 0x88) and squares[t] == n:
            return True

    for offset in KING_OFFSETS:
        t = sq + offset
        if not (t & 0x88) and squares[t] == k:
            return True

    for offset in BISHOP_OFFSETS:
        t = sq + offset
        while not (t & 0x88):
            piece = squares[t]
            if piece is not None:
                if piece == b or piece == q:
                    return True
                break
            t += offset

    for offset in ROOK_OFFSETS:
        t = sq + offset
        while not (t & 0x88):
            piece = squares[t]
            if piece is not None:
                if piece == r or piece == q:
                    return True
                break
            t += offset

    return False
