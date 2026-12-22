"""End-to-end coaching cycle: screenshot -> FEN -> search -> overlay + tip."""

import tempfile
import unittest
from pathlib import Path

from coach.app import coach, mate_in_from_score
from coach.overlay.overlay import HeadlessOverlay
from coach.screen_reader.templates import load_templates
from engine.board import Board
from engine.search import MATE
from tests.helpers.board_render import render_board, save_template_set

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"


class CoachIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        save_template_set(base / "pieces")
        cls.templates = load_templates(base / "pieces")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_full_cycle(self):
        image = render_board(Board(KIWIPETE))
        overlay = HeadlessOverlay()
        spoken = []

        coaching = coach(
            image, self.templates,
            side_to_move="w", castling="KQkq", depth=2,
            overlay=overlay, speaker=spoken.append,
        )

        self.assertEqual(coaching.fen.split()[0], KIWIPETE.split()[0])
        self.assertIsNotNone(coaching.best_move)
        self.assertTrue(coaching.tip)
        self.assertEqual(len(overlay.arrows), 1)
        self.assertEqual(overlay.arrows[0].from_sq, coaching.best_move.from_sq)
        self.assertEqual(overlay.arrows[0].to_sq, coaching.best_move.to_sq)
        self.assertEqual(spoken, [coaching.tip])

    def test_mate_conversion(self):
        self.assertEqual(mate_in_from_score(MATE - 1), 1)   # mate in 1 move
        self.assertEqual(mate_in_from_score(MATE - 3), 2)   # mate in 2 moves
        self.assertEqual(mate_in_from_score(-(MATE - 3)), -2)
        self.assertIsNone(mate_in_from_score(50))


if __name__ == "__main__":
    unittest.main()
