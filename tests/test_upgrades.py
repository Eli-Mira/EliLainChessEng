"""Regression tests for connected coach/engine upgrades."""

import subprocess
import sys
import unittest
from pathlib import Path

from coach.review import THEME_FORK, classify_theme, explain_mistake
from coach.voice import tts
from engine.board import Board
from engine.search import search
from engine.tt import TranspositionTable
from engine.uci import parse_move

ROOT = Path(__file__).resolve().parent.parent


class UpgradeTests(unittest.TestCase):
    def test_search_emits_multi_move_pv(self):
        tt = TranspositionTable()
        res = search(Board(), max_depth=4, tt=tt)
        self.assertIsNotNone(res.best_move)
        self.assertGreaterEqual(len(res.pv), 2)
        self.assertEqual(res.pv[0], res.best_move)

    def test_explain_mistake_detects_knight_fork(self):
        # White knight on d5 can jump to c7 forking king (e8) and rook (a8).
        fen = "r3k3/8/8/3N4/8/8/8/4K3 w - - 0 1"
        board = Board(fen)
        best = parse_move(board, "d5c7")
        played = parse_move(board, "d5b4")
        self.assertEqual(classify_theme(board, played, best, 500), THEME_FORK)
        msg = explain_mistake(board, played, best, 500)
        self.assertIn("fork", msg.lower())
        self.assertIn("d5c7", msg)

    def test_explain_mistake_detects_hanging_piece(self):
        # White queen moves to a square attacked by Black rook and undefended.
        fen = "4k3/8/8/8/3r4/8/8/3QK3 w - - 0 1"
        board = Board(fen)
        played = parse_move(board, "d1d3")
        best = parse_move(board, "d1d4")
        msg = explain_mistake(board, played, best, 900)
        self.assertTrue(msg)
        self.assertIn("d1d4", msg)

    def test_uci_handles_utf8_bom_and_builtin_evalfile(self):
        proc = subprocess.Popen(
            [sys.executable, "main.py", "uci"],
            cwd=ROOT,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        out, err = proc.communicate(
            b"\xef\xbb\xbfuci\nsetoption name EvalFile value builtin\nisready\nquit\n",
            timeout=15,
        )
        text = out.decode("utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, err.decode("utf-8", errors="replace"))
        self.assertIn("id name EliLainChessEng", text)
        self.assertIn("uciok", text)
        self.assertIn("loaded EvalFile", text)
        self.assertIn("readyok", text)

    def test_tts_backend_detected_on_windows(self):
        backend = tts.choose_backend()
        if sys.platform == "win32":
            self.assertIn(backend, ("pyttsx3", "sapi"))


if __name__ == "__main__":
    unittest.main()
