"""Perft regression tests against published reference values.

Reference positions and node counts come from the well-known perft
suite used by virtually every engine (Startpos, Kiwipete, Position 3/5).
Deep cases are opt-in because pure Python is slow:

    PERFT_DEEP=1 python3 -m unittest discover -s tests -v
"""

import os
import unittest

from engine.board import Board
from engine.perft import perft


KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
POSITION_3 = "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"
POSITION_5 = "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8"

DEEP = bool(os.environ.get("PERFT_DEEP"))


class PerftTests(unittest.TestCase):
    def check(self, fen, cases):
        board = Board(fen)
        for depth, expected in cases:
            with self.subTest(fen=fen, depth=depth):
                self.assertEqual(perft(board, depth), expected)

    def test_start_position(self):
        self.check(Board.START_FEN, ((1, 20), (2, 400), (3, 8902)))

    def test_kiwipete(self):
        # Castling, en passant and pins all present -- the classic bug-catcher.
        self.check(KIWIPETE, ((1, 48), (2, 2039)))

    def test_position_3(self):
        # Rook/pawn endgame with en passant and promotion races.
        self.check(POSITION_3, ((1, 14), (2, 191), (3, 2812)))

    def test_position_5(self):
        self.check(POSITION_5, ((1, 44), (2, 1486)))

    def test_fen_roundtrip(self):
        for fen in (Board.START_FEN, KIWIPETE, POSITION_3, POSITION_5):
            self.assertEqual(Board(fen).to_fen(), fen)

    @unittest.skipUnless(DEEP, "set PERFT_DEEP=1 to run deep perft")
    def test_deep(self):
        self.check(Board.START_FEN, ((4, 197281),))
        self.check(KIWIPETE, ((3, 97862),))
        self.check(POSITION_3, ((4, 43238),))
        self.check(POSITION_5, ((3, 62379),))


if __name__ == "__main__":
    unittest.main()
