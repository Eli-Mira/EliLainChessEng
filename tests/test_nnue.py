"""NNUE pipeline tests: C matches the reference, perspective is right."""

import random
import tempfile
import unittest
from pathlib import Path

from engine import nnue
from engine.board import Board
from engine.search import search
from engine.movegen import generate_legal_moves

KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"


def make_weights(seed=3, hidden=8):
    rng = random.Random(seed)
    w1 = [[rng.uniform(-0.5, 0.5) for _ in range(nnue.INPUT_SIZE)] for _ in range(hidden)]
    b1 = [rng.uniform(-0.1, 0.1) for _ in range(hidden)]
    w2 = [rng.uniform(-1, 1) for _ in range(hidden)]
    return nnue.Weights(w1, b1, w2, 0.25)


class NnueTests(unittest.TestCase):
    def test_features_start_position(self):
        self.assertEqual(len(nnue.features(Board())), 32)

    def test_c_matches_python_reference(self):
        weights = make_weights()
        try:
            net = nnue.Net(weights, backend="c")
        except (OSError, RuntimeError) as error:
            self.skipTest(f"native NNUE C library unavailable on this host: {error}")
        try:
            for fen in (Board.START_FEN, KIWIPETE,
                        "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1"):
                board = Board(fen)
                active = nnue.features(board)
                self.assertAlmostEqual(net.eval(active),
                                       nnue.eval_python(weights, active), places=3)
        finally:
            net.close()

    def test_auto_backend_falls_back_cleanly(self):
        weights = make_weights()
        net = nnue.Net(weights, backend="auto")
        try:
            self.assertIn(net.backend, ("c", "python"))
            active = nnue.features(Board())
            self.assertAlmostEqual(net.eval(active),
                                   nnue.eval_python(weights, active), places=3)
        finally:
            net.close()

    def test_evaluate_is_side_to_move_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.json"
            make_weights().save(path)
            nnue.load(path, backend="python")
            try:
                white = Board("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
                black = Board("4k3/8/8/8/8/8/4P3/4K3 b - - 0 1")
                self.assertEqual(nnue.evaluate(white), -nnue.evaluate(black))
            finally:
                nnue.clear()

    def test_no_net_means_no_score(self):
        nnue.clear()
        self.assertIsNone(nnue.evaluate(Board()))

    def test_weights_json_roundtrip(self):
        weights = make_weights()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "w.json"
            weights.save(path)
            loaded = nnue.Weights.load(path)
        self.assertEqual(loaded.w1, weights.w1)
        self.assertEqual(loaded.b2, weights.b2)

    def test_search_runs_with_nnue_loaded(self):
        weights_path = Path(__file__).resolve().parent.parent / "weights" / "nnue_tiny.json"
        if not weights_path.exists():
            self.skipTest("trained weights not present")
        nnue.load(str(weights_path), backend="auto")
        try:
            board = Board(KIWIPETE)
            result = search(board, max_depth=2)
            self.assertIn(result.best_move, generate_legal_moves(board))
        finally:
            nnue.clear()


if __name__ == "__main__":
    unittest.main()
