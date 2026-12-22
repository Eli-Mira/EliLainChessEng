"""Recognizer tests: render a board, recognize it, compare with the FEN."""

import tempfile
import unittest
from pathlib import Path

from coach.screen_reader.image import Image
from coach.screen_reader.recognize import recognize
from coach.screen_reader.templates import load_templates
from engine.board import Board
from tests.helpers.board_render import render_board, save_template_set

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"


class RecognizerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        save_template_set(base / "pieces")
        cls.templates = load_templates(base / "pieces")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def roundtrip(self, fen, flipped=False):
        board = Board(fen)
        image = render_board(board, flipped=flipped)
        recognition = recognize(image, self.templates, flipped=flipped)

        self.assertEqual(recognition.fen.split()[0], fen.split()[0], msg=recognition.fen)
        self.assertEqual(recognition.flipped, flipped)

        expected = [None] * 64
        from engine.core import BOARD_SQUARES, file_of, rank_of
        for sq in BOARD_SQUARES:
            expected[rank_of(sq) * 8 + file_of(sq)] = board.squares[sq]
        self.assertEqual(recognition.pieces, expected)

        # The FEN we emit must be a position the engine itself accepts.
        reloaded = Board(recognition.fen)
        self.assertEqual(reloaded.to_fen(), recognition.fen)

    def test_start_position(self):
        self.roundtrip(Board.START_FEN)

    def test_kiwipete_all_piece_types(self):
        self.roundtrip(KIWIPETE)

    def test_flipped_board(self):
        self.roundtrip(Board.START_FEN, flipped=True)

    def test_sparse_endgame(self):
        self.roundtrip("8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1")

    def test_no_board_raises(self):
        with self.assertRaises(ValueError):
            recognize(Image(10, 10), self.templates)

    def test_explicit_bbox_skips_detection(self):
        # render_board puts the 8x8 board at (20, 20)-(340, 340).
        image = render_board(Board(Board.START_FEN))
        recognition = recognize(image, self.templates, bbox=(20, 20, 340, 340))
        self.assertEqual(recognition.fen.split()[0], Board.START_FEN.split()[0])


if __name__ == "__main__":
    unittest.main()
