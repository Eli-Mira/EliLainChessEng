"""Attack detection on the 0x88 mailbox.

``is_square_attacked`` answers the only question check detection needs:
can any piece of colour X attack square S? It is also the hot path of
the legal-move filter, so the cheapest attackers (pawns, knights) are
tested before sliding rays.
"""

from .core import WHITE, PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING, on_board

KNIGHT_OFFSETS = (33, 31, 18, 14, -33, -31, -18, -14)
BISHOP_OFFSETS = (17, 15, -17, -15)
ROOK_OFFSETS = (16, 1, -16, -1)
KING_OFFSETS = (17, 16, 15, 1, -1, -15, -16, -17)


def _has_piece(squares, sq, kind, color):
    if not on_board(sq):
        return False
    piece = squares[sq]
    if piece is None or piece.upper() != kind:
        return False
    return (color == WHITE) == piece.isupper()


def is_square_attacked(board, sq, by_color):
    squares = board.squares

    # Pawns: a white pawn attacks upward, so it must sit one rank below
    # the target square; a black pawn sits one rank above it.
    if by_color == WHITE:
        if _has_piece(squares, sq - 15, PAWN, by_color) or _has_piece(squares, sq - 17, PAWN, by_color):
            return True
    else:
        if _has_piece(squares, sq + 15, PAWN, by_color) or _has_piece(squares, sq + 17, PAWN, by_color):
            return True

    for offset in KNIGHT_OFFSETS:
        if _has_piece(squares, sq + offset, KNIGHT, by_color):
            return True

    for offset in KING_OFFSETS:
        if _has_piece(squares, sq + offset, KING, by_color):
            return True

    # Sliders: walk each ray until it leaves the board or hits a piece.
    # Only the first piece on a ray matters -- everything behind it is
    # blocked -- so stop at the first occupant.
    for offsets, sliders in ((BISHOP_OFFSETS, (BISHOP, QUEEN)), (ROOK_OFFSETS, (ROOK, QUEEN))):
        for offset in offsets:
            target = sq + offset
            while on_board(target):
                piece = squares[target]
                if piece is not None:
                    if piece.upper() in sliders and (by_color == WHITE) == piece.isupper():
                        return True
                    break
                target += offset

    return False
