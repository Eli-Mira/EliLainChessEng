"""Core chess vocabulary shared by the whole engine.

Geometry -- the 0x88 mailbox
    The board is a flat 16x8 grid indexed ``rank * 16 + file``. Only the
    first 8 files of every rank are real squares; the other half is
    padding. A target square that walked off the board always lands in
    that padding, so one bit test -- ``square & 0x88`` -- rejects it.
    Compared to a plain 8x8 array this removes per-direction bounds
    checks from the move generator, where most of the code lives.

Pieces -- one character
    ``None`` for empty, ``"P"``..``"K"`` for white and ``"p"``..``"k"``
    for black: exactly the FEN alphabet, so parsing is trivial and board
    dumps stay readable. A compiled engine would use ints or bitboards;
    that swap is isolated behind these helpers.
"""

from typing import NamedTuple

WHITE, BLACK = 0, 1

EMPTY = None

PAWN, KNIGHT, BISHOP, ROOK, QUEEN, KING = "P", "N", "B", "R", "Q", "K"

# Castling rights live in a 4-bit mask on the Board.
CASTLE_WK, CASTLE_WQ, CASTLE_BK, CASTLE_BQ = 1, 2, 4, 8
CASTLE_ALL = CASTLE_WK | CASTLE_WQ | CASTLE_BK | CASTLE_BQ

# Flags stored on every Move (bitmask).
CAPTURE = 1
DOUBLE_PUSH = 2
EN_PASSANT = 4
CASTLE_KINGSIDE = 8
CASTLE_QUEENSIDE = 16
PROMOTION = 32


def piece_type(piece):
    """'P' or 'p' -> 'P'; None stays None."""
    return piece.upper() if piece else None


def piece_color(piece):
    return WHITE if piece and piece.isupper() else BLACK


def make_square(file, rank):
    return rank * 16 + file


def file_of(sq):
    return sq & 7


def rank_of(sq):
    return sq >> 4


def on_board(sq):
    """True only for the 64 real squares of the 0x88 board."""
    return (sq & 0x88) == 0


def square_name(sq):
    if not on_board(sq):
        return "-"
    return "abcdefgh"[file_of(sq)] + "12345678"[rank_of(sq)]


def parse_square(name):
    return make_square(ord(name[0]) - ord("a"), int(name[1]) - 1)


BOARD_SQUARES = tuple(sq for sq in range(128) if on_board(sq))


class Move(NamedTuple):
    from_sq: int
    to_sq: int
    promo: str | None = None
    flags: int = 0

    def __str__(self):
        text = square_name(self.from_sq) + square_name(self.to_sq)
        if self.promo:
            text += self.promo.lower()
        return text
