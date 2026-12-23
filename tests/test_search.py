"""Search correctness tests: mates must be found, moves must be legal."""

import time
import unittest

from engine.board import Board
from engine.core import Move
from engine.movegen import generate_legal_moves
from engine.search import MATE, MATE_THRESHOLD, search, score_to_uci


class SearchTests(unittest.TestCase):
    def test_back_rank_mate_in_one(self):
        # Ra8# -- the rook on a1 mates the boxed-in king on g8.
        board = Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
        result = search(board, max_depth=2)
        self.assertEqual(str(result.best_move), "a1a8")
        self.assertGreaterEqual(result.score, MATE_THRESHOLD)

    def test_mate_in_one_at_depth_one(self):
        # Quiescence must find the mate even at depth 1: it searches all
        # evasions when in check and scores checkmate properly.
        board = Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
        result = search(board, max_depth=1)
        self.assertEqual(str(result.best_move), "a1a8")
        self.assertGreaterEqual(result.score, MATE_THRESHOLD)

    def test_checkmated_root_reports_mate(self):
        # Fool's mate: White is checkmated and has no move.
        board = Board("rnb1kbnr/pppp1ppp/8/4p3/6Pq/5P2/PPPPP2P/RNBQKBNR w KQkq - 1 2")
        result = search(board, max_depth=2)
        self.assertIsNone(result.best_move)
        self.assertLessEqual(result.score, -MATE_THRESHOLD)

    def test_zero_movetime_is_a_real_limit(self):
        start = time.monotonic()
        result = search(Board(), max_depth=64, time_limit=0.0)
        self.assertLess(time.monotonic() - start, 5)
        self.assertIsNotNone(result.best_move)

    def test_fools_mate(self):
        # After 1.f3 e5 2.g4, Qh4 is mate.
        board = Board("rnbqkbnr/pppp1ppp/8/4p3/6P1/5P2/PPPPP2P/RNBQKBNR b KQkq g3 0 2")
        result = search(board, max_depth=2)
        self.assertEqual(str(result.best_move), "d8h4")
        self.assertGreaterEqual(result.score, MATE_THRESHOLD)

    def test_quiescence_wins_free_queen(self):
        # At depth 1 only quiescence can see Rxh4 winning the queen.
        board = Board("k7/8/8/8/7q/8/8/K6R w - - 0 1")
        result = search(board, max_depth=1)
        self.assertEqual(str(result.best_move), "h1h4")

    def test_stalemate_has_no_move(self):
        board = Board("k7/8/1Q6/8/8/8/8/K7 b - - 0 1")
        result = search(board, max_depth=2)
        self.assertIsNone(result.best_move)
        self.assertEqual(result.score, 0)

    def test_best_move_is_always_legal(self):
        positions = [
            Board.START_FEN,
            "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
            "8/2p5/3p4/KP5r/1R3p1k/8/4P1P1/8 w - - 0 1",
            "rnbq1k1r/pp1Pbppp/2p5/8/2B5/8/PPP1NnPP/RNBQK2R w KQ - 1 8",
        ]
        for fen in positions:
            with self.subTest(fen=fen):
                board = Board(fen)
                legal = generate_legal_moves(board)
                result = search(board, max_depth=3)
                self.assertIn(result.best_move, legal)

    def test_mate_still_found_deeper_with_tt(self):
        board = Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
        result = search(board, max_depth=4)
        self.assertEqual(str(result.best_move), "a1a8")
        self.assertGreaterEqual(result.score, MATE_THRESHOLD)

    def test_shared_tt_across_positions(self):
        from engine.tt import TranspositionTable
        tt = TranspositionTable(entries=1 << 10)
        positions = [
            Board.START_FEN,
            "rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1",
            "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2",
        ]
        for fen in positions:
            board = Board(fen)
            legal = generate_legal_moves(board)
            result = search(board, max_depth=3, tt=tt)
            self.assertIn(result.best_move, legal)
            self.assertEqual(board.to_fen(), fen)  # board restored after search
        self.assertGreater(tt.probes, 0)
        self.assertGreater(tt.hits, 0)

    def test_null_move_positions(self):
        # Pawn-only endgame: null move must be disabled (zugzwang), and
        # a normal middlegame: enabled. Both must return a legal move.
        for fen in ("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1",
                    "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"):
            with self.subTest(fen=fen):
                board = Board(fen)
                result = search(board, max_depth=4)
                self.assertIn(result.best_move, generate_legal_moves(board))

    def test_depth_progression_is_reported(self):
        depths = []
        board = Board()
        search(board, max_depth=3, info=lambda i: depths.append(i.depth))
        self.assertEqual(depths, [1, 2, 3])

    def test_score_formatting(self):
        self.assertEqual(score_to_uci(25), "cp 25")
        self.assertEqual(score_to_uci(-25), "cp -25")
        self.assertEqual(score_to_uci(MATE - 1), "mate 1")   # mate on the next move
        self.assertEqual(score_to_uci(MATE - 3), "mate 2")   # mate in two moves
        self.assertEqual(score_to_uci(-(MATE - 1)), "mate -1")


if __name__ == "__main__":
    unittest.main()
