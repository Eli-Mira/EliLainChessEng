"""Calibration tests: extract templates from a screenshot, then recognize."""

import tempfile
import unittest
from pathlib import Path

from coach.screen_reader.calibrate import calibrate
from coach.screen_reader.recognize import recognize
from coach.screen_reader.templates import load_template_sets, load_templates
from engine.board import Board
from tests.helpers.board_render import render_board

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"
POSITION_3 = "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"

# A second "theme": different square colours and slightly smaller glyphs,
# mimicking how a GUI's piece art changes with the board theme.
BLUE = dict(light_color=(222, 227, 230), dark_color=(82, 123, 155), glyph_margin=6)


class CalibrateTests(unittest.TestCase):
    def test_calibrate_then_recognize_another_position(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            saved = calibrate(render_board(Board(KIWIPETE)), KIWIPETE,
                              base / "pieces", theme="synthetic")
            self.assertIn("wK", saved)

            templates = load_templates(base / "pieces")
            recognition = recognize(render_board(Board(POSITION_3)), templates)
            self.assertEqual(recognition.fen.split()[0], POSITION_3.split()[0])
            self.assertEqual(recognition.theme, "synthetic")

    def test_multiple_themes_are_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            calibrate(render_board(Board(KIWIPETE)), KIWIPETE,
                      base / "pieces", theme="classic")
            calibrate(render_board(Board(KIWIPETE), **BLUE), KIWIPETE,
                      base / "pieces", theme="blue")

            self.assertEqual(set(load_template_sets(base / "pieces")), {"classic", "blue"})
            templates = load_templates(base / "pieces")

            classic = recognize(render_board(Board(KIWIPETE)), templates)
            blue = recognize(render_board(Board(KIWIPETE), **BLUE), templates)

            self.assertEqual(classic.theme, "classic")
            self.assertEqual(blue.theme, "blue")
            self.assertEqual(classic.fen.split()[0], KIWIPETE.split()[0])
            self.assertEqual(blue.fen.split()[0], KIWIPETE.split()[0])

    def test_theme_filter_restricts_matching(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            calibrate(render_board(Board(KIWIPETE)), KIWIPETE,
                      base / "pieces", theme="classic")
            templates = load_templates(base / "pieces")
            recognition = recognize(render_board(Board(KIWIPETE)), templates,
                                    theme="classic")
            self.assertEqual(recognition.fen.split()[0], KIWIPETE.split()[0])
            with self.assertRaises(ValueError):
                recognize(render_board(Board(KIWIPETE)), templates, theme="nope")

    def test_invalid_fen_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with self.assertRaises(ValueError):
                calibrate(render_board(Board(KIWIPETE)), "not a fen", base / "pieces")
            self.assertFalse((base / "pieces").exists())


if __name__ == "__main__":
    unittest.main()
