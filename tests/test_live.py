"""Live coach tests: a sequence of rendered frames drives the loop."""

import json
import tempfile
import unittest
from pathlib import Path

from coach.live import BLUNDER_THRESHOLD, LiveCoach, infer_mover, run_live
from coach.overlay.overlay import HeadlessOverlay
from coach.screen_reader.templates import load_templates
from engine.board import Board
from engine.core import WHITE
from tests.helpers.board_render import render_board, save_template_set

START = Board.START_FEN
AFTER_E4 = "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
AFTER_E5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
AFTER_QH5 = "rnbqkbnr/pppp1ppp/8/4p2Q/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 1 2"
AFTER_NC6 = "r1bqkbnr/pppp1ppp/2n5/4p2Q/4P3/8/PPPP1PPP/RNB1KBNR w KQkq - 2 3"
AFTER_QF7 = "r1bqkbnr/pppp1Qpp/2n5/4p3/4P3/8/PPPP1PPP/RNB1KBNR b KQkq - 0 3"

BLUNDER_LINE = (START, AFTER_E4, AFTER_E5, AFTER_QH5, AFTER_NC6, AFTER_QF7)


def placement(fen):
    return fen.split()[0]


class InferMoverTests(unittest.TestCase):
    def test_normal_move(self):
        self.assertEqual(infer_mover(placement(START), placement(AFTER_E4)), WHITE)

    def test_castling(self):
        before = "r3k2r/8/8/8/8/8/8/R3K2R"
        after = "r3k2r/8/8/8/8/8/8/R4RK1"
        self.assertEqual(infer_mover(before, after), WHITE)

    def test_en_passant(self):
        before = "8/8/8/3pP3/8/8/8/8"
        after = "8/8/3P4/8/8/8/8/8"
        self.assertEqual(infer_mover(before, after), WHITE)


class LiveCoachTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        base = Path(cls.tmp.name)
        save_template_set(base / "pieces")
        cls.templates = load_templates(base / "pieces")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def coach(self):
        return LiveCoach(self.templates, depth=2, castling="KQkq")

    def test_duplicate_frames_are_ignored(self):
        coach = self.coach()
        results = [coach.on_image(render_board(Board(START))) for _ in range(3)]
        self.assertEqual(sum(r is not None for r in results), 1)

    def test_played_move_is_identified(self):
        coach = self.coach()
        for fen in (START, AFTER_E4):
            result = coach.on_image(render_board(Board(fen)))
        self.assertEqual(str(result.played), "e2e4")

    def test_blunder_is_flagged_and_journaled(self):
        coach = self.coach()
        results = [coach.on_image(render_board(Board(fen))) for fen in BLUNDER_LINE]
        last = results[-1]
        self.assertEqual(str(last.played), "h5f7")
        self.assertIsNotNone(last.loss)
        self.assertGreaterEqual(last.loss, BLUNDER_THRESHOLD)
        self.assertIn("h5f7", last.tip)
        self.assertTrue(any(entry["played"] == "h5f7" for entry in coach.journal))

    def test_journal_roundtrip(self):
        coach = self.coach()
        for fen in BLUNDER_LINE:
            coach.on_image(render_board(Board(fen)))
        path = Path(self.tmp.name) / "journal.jsonl"
        coach.save_journal(path)
        entries = [json.loads(line) for line in path.read_text().splitlines()]
        self.assertEqual(entries, coach.journal)
        self.assertTrue(all({"fen", "played", "best", "loss"} <= set(e) for e in entries))

    def test_run_live_processes_frames_until_none(self):
        coach = self.coach()
        frames = iter([render_board(Board(fen)) for fen in (START, AFTER_E4)] + [None])
        overlay = HeadlessOverlay()
        tips = []
        run_live(lambda: next(frames), coach,
                 overlay=overlay, speaker=tips.append)
        self.assertEqual(len(tips), 2)
        self.assertEqual(len(overlay.arrows), 1)  # arrows replaced each frame


if __name__ == "__main__":
    unittest.main()
