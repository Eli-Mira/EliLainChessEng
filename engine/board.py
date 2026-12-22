"""Board state: 0x88 mailbox, FEN I/O, and make/unmake.

make/unmake is the backbone of both perft and search: instead of copying
the position for every move, one board is mutated and restored from an
undo stack. Copying 128 entries per node would dominate runtime.
"""

from .core import (
    WHITE, BLACK, PAWN, KING,
    CASTLE_WK, CASTLE_WQ, CASTLE_BK, CASTLE_BQ, CASTLE_ALL,
    DOUBLE_PUSH, EN_PASSANT, CASTLE_KINGSIDE, CASTLE_QUEENSIDE,
    make_square, square_name, parse_square, piece_color, on_board,
)
from .attacks import is_square_attacked

# For every square: which castling rights survive when a piece leaves or
# arrives there. AND-ing both squares' masks into the rights in one line
# covers "rook moved", "rook captured" and "king moved" at once.
CASTLE_RIGHTS_MASK = [CASTLE_ALL] * 128
CASTLE_RIGHTS_MASK[make_square(0, 0)] = CASTLE_ALL & ~CASTLE_WQ  # a1
CASTLE_RIGHTS_MASK[make_square(7, 0)] = CASTLE_ALL & ~CASTLE_WK  # h1
CASTLE_RIGHTS_MASK[make_square(0, 7)] = CASTLE_ALL & ~CASTLE_BQ  # a8
CASTLE_RIGHTS_MASK[make_square(7, 7)] = CASTLE_ALL & ~CASTLE_BK  # h8
CASTLE_RIGHTS_MASK[make_square(4, 0)] = CASTLE_ALL & ~(CASTLE_WK | CASTLE_WQ)  # e1
CASTLE_RIGHTS_MASK[make_square(4, 7)] = CASTLE_ALL & ~(CASTLE_BK | CASTLE_BQ)  # e8


class Board:
    START_FEN = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1"

    def __init__(self, fen=START_FEN):
        self.squares = [None] * 128
        self.side_to_move = WHITE
        self.castling = 0
        self.ep_square = -1
        self.halfmove = 0
        self.fullmove = 1
        self.king_sq = [-1, -1]
        self._history = []
        if fen:
            self.set_fen(fen)

    # ------------------------------------------------------------------
    # FEN
    # ------------------------------------------------------------------

    def set_fen(self, fen):
        parts = fen.split()
        if len(parts) < 4:
            raise ValueError(f"invalid FEN: {fen!r}")

        self.squares = [None] * 128
        self.king_sq = [-1, -1]
        self._history = []

        rank, file = 7, 0  # FEN starts at rank 8
        king_count = {WHITE: 0, BLACK: 0}
        for ch in parts[0]:
            if ch == "/":
                rank -= 1
                file = 0
                if rank < 0:
                    raise ValueError(f"invalid FEN: too many ranks in {fen!r}")
            elif ch.isdigit():
                file += int(ch)
                if file > 8:
                    raise ValueError(f"invalid FEN: rank too long in {fen!r}")
            else:
                if file > 7:
                    raise ValueError(f"invalid FEN: rank too long in {fen!r}")
                sq = make_square(file, rank)
                self.squares[sq] = ch
                if ch.upper() == KING:
                    self.king_sq[piece_color(ch)] = sq
                    king_count[piece_color(ch)] += 1
                file += 1

        if rank != 0:
            raise ValueError(f"invalid FEN: expected 8 ranks in {fen!r}")
        if king_count[WHITE] != 1 or king_count[BLACK] != 1:
            raise ValueError(f"invalid FEN: exactly one king per side required in {fen!r}")

        self.side_to_move = WHITE if parts[1] == "w" else BLACK

        self.castling = 0
        if "K" in parts[2]:
            self.castling |= CASTLE_WK
        if "Q" in parts[2]:
            self.castling |= CASTLE_WQ
        if "k" in parts[2]:
            self.castling |= CASTLE_BK
        if "q" in parts[2]:
            self.castling |= CASTLE_BQ

        self.ep_square = -1 if parts[3] == "-" else parse_square(parts[3])
        self.halfmove = int(parts[4]) if len(parts) > 4 else 0
        self.fullmove = int(parts[5]) if len(parts) > 5 else 1

    def to_fen(self):
        rows = []
        for rank in range(7, -1, -1):
            row, empty = "", 0
            for file in range(8):
                piece = self.squares[make_square(file, rank)]
                if piece is None:
                    empty += 1
                else:
                    if empty:
                        row += str(empty)
                        empty = 0
                    row += piece
            if empty:
                row += str(empty)
            rows.append(row)

        fen = "/".join(rows)
        fen += " w " if self.side_to_move == WHITE else " b "

        rights = ""
        if self.castling & CASTLE_WK:
            rights += "K"
        if self.castling & CASTLE_WQ:
            rights += "Q"
        if self.castling & CASTLE_BK:
            rights += "k"
        if self.castling & CASTLE_BQ:
            rights += "q"
        fen += rights or "-"
        fen += " " + ("-" if self.ep_square < 0 else square_name(self.ep_square))
        fen += f" {self.halfmove} {self.fullmove}"
        return fen

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def in_check(self, color=None):
        color = self.side_to_move if color is None else color
        return is_square_attacked(self, self.king_sq[color], color ^ 1)

    def __str__(self):
        lines = []
        for rank in range(7, -1, -1):
            row = [self.squares[make_square(file, rank)] or "." for file in range(8)]
            lines.append(f"{rank + 1} " + " ".join(row))
        lines.append("  a b c d e f g h")
        lines.append(f"FEN: {self.to_fen()}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # History (used by search to unwind after an abort)
    # ------------------------------------------------------------------

    @property
    def history_length(self):
        return len(self._history)

    def unwind(self, target):
        """Undo moves until the history is back to ``target``.

        A search stopped mid-tree can leave moves half-applied; unwinding
        by count restores the exact root position without try/finally in
        every node.
        """
        while len(self._history) > target:
            self.unmake_move()

    # ------------------------------------------------------------------
    # make / unmake
    # ------------------------------------------------------------------

    def make_move(self, move):
        from_sq, to_sq = move.from_sq, move.to_sq
        piece = self.squares[from_sq]

        captured_sq = to_sq
        if move.flags & EN_PASSANT:
            # The captured pawn sits behind the destination square.
            captured_sq = to_sq - 16 if piece.isupper() else to_sq + 16
        captured = self.squares[captured_sq]

        # Full undo record: everything this move can change that is not
        # reconstructed from the move itself.
        self._history.append((
            move, captured, captured_sq, self.ep_square, self.castling,
            self.halfmove, self.fullmove, self.king_sq[0], self.king_sq[1],
        ))

        self.squares[to_sq] = piece
        self.squares[from_sq] = None
        if captured_sq != to_sq:
            self.squares[captured_sq] = None

        if move.promo:
            self.squares[to_sq] = move.promo if piece.isupper() else move.promo.lower()

        # Castling also moves the rook; the king's destination square
        # identifies which side, and the offsets are rank-independent.
        if move.flags & CASTLE_KINGSIDE:
            self.squares[to_sq - 1] = self.squares[to_sq + 1]
            self.squares[to_sq + 1] = None
        elif move.flags & CASTLE_QUEENSIDE:
            self.squares[to_sq + 1] = self.squares[to_sq - 2]
            self.squares[to_sq - 2] = None

        if piece.upper() == KING:
            self.king_sq[piece_color(piece)] = to_sq

        self.castling &= CASTLE_RIGHTS_MASK[from_sq] & CASTLE_RIGHTS_MASK[to_sq]

        # An en-passant target is only meaningful (and only standard FEN)
        # when an enemy pawn is actually next to the pushed pawn.
        self.ep_square = -1
        if move.flags & DOUBLE_PUSH:
            target = (from_sq + to_sq) // 2
            enemy_pawn = "p" if piece.isupper() else "P"
            if ((on_board(to_sq - 1) and self.squares[to_sq - 1] == enemy_pawn)
                    or (on_board(to_sq + 1) and self.squares[to_sq + 1] == enemy_pawn)):
                self.ep_square = target

        if piece.upper() == PAWN or captured is not None:
            self.halfmove = 0
        else:
            self.halfmove += 1

        if self.side_to_move == BLACK:
            self.fullmove += 1
        self.side_to_move ^= 1

    def unmake_move(self):
        (move, captured, captured_sq, ep, castling,
         halfmove, fullmove, king_w, king_b) = self._history.pop()

        from_sq, to_sq = move.from_sq, move.to_sq
        piece = self.squares[to_sq]

        if move.promo:
            self.squares[from_sq] = PAWN if piece.isupper() else PAWN.lower()
        else:
            self.squares[from_sq] = piece

        self.squares[to_sq] = None
        if captured_sq != to_sq:
            self.squares[captured_sq] = captured
        elif captured is not None:
            self.squares[to_sq] = captured

        if move.flags & CASTLE_KINGSIDE:
            self.squares[to_sq + 1] = self.squares[to_sq - 1]
            self.squares[to_sq - 1] = None
        elif move.flags & CASTLE_QUEENSIDE:
            self.squares[to_sq - 2] = self.squares[to_sq + 1]
            self.squares[to_sq + 1] = None

        self.ep_square = ep
        self.castling = castling
        self.halfmove = halfmove
        self.fullmove = fullmove
        self.king_sq[0] = king_w
        self.king_sq[1] = king_b
        self.side_to_move ^= 1
