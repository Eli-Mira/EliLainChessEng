"""Board state tests: FEN validation, en passant, make/unmake."""

import random
import unittest

from engine.board import Board
from engine.core import parse_square
from engine.movegen import generate_legal_moves


class FenValidationTests(unittest.TestCase):
    def test_rejects_rank_with_nine_files(self):
        with self.assertRaises(ValueError):
            Board("ppppppppp/8/8/8/8/8/8/4K3 w - - 0 1")

    def test_rejects_missing_king(self):
        with self.assertRaises(ValueError):
            Board("8/8/8/8/8/8/8/8 w - - 0 1")

    def test_rejects_duplicate_king(self):
        with self.assertRaises(ValueError):
            Board("4k3/8/8/8/8/8/8/4K1K1 w - - 0 1")

    def test_rejects_too_many_ranks(self):
        with self.assertRaises(ValueError):
            Board("8/8/8/8/8/8/8/8/8 w - - 0 1")


class EnPassantTests(unittest.TestCase):
    def test_ep_is_emitted_when_capturable(self):
        # A black pawn on d4 can answer e2-e4 with ...exd3 e.p.
        board = Board("4k3/8/8/8/3p4/8/4P3/4K3 w - - 0 1")
        move = next(m for m in generate_legal_moves(board) if str(m) == "e2e4")
        board.make_move(move)
        self.assertEqual(board.ep_square, parse_square("e3"))
        self.assertIn(" e3 ", board.to_fen())

    def test_ep_is_not_emitted_without_enemy_pawn(self):
        board = Board("4k3/8/8/8/8/8/4P3/4K3 w - - 0 1")
        move = next(m for m in generate_legal_moves(board) if str(m) == "e2e4")
        board.make_move(move)
        self.assertEqual(board.ep_square, -1)
        self.assertIn(" - ", board.to_fen())

    def test_stale_ep_cannot_capture_a_non_pawn(self):
        # FEN claims d3 is an e.p. target, but the piece beside it is a
        # white knight -- the capture must not be generated (it would
        # silently delete the knight).
        board = Board("4k3/8/8/8/2pN4/8/8/4K3 b - d3 0 1")
        moves = [str(m) for m in generate_legal_moves(board)]
        self.assertNotIn("c4d3", moves)

    def test_legal_ep_capture_is_generated(self):
        board = Board("4k3/8/8/8/3pP3/8/8/4K3 b - e3 0 1")
        moves = [str(m) for m in generate_legal_moves(board)]
        self.assertIn("d4e3", moves)


class MakeUnmakeTests(unittest.TestCase):
    KIWIPETE = "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1"

    def test_unmake_restores_exact_position(self):
        board = Board(self.KIWIPETE)
        before = board.to_fen()
        for move in generate_legal_moves(board):
            board.make_move(move)
            board.unmake_move()
            self.assertEqual(board.to_fen(), before, msg=str(move))

    def test_unwind_restores_root_position(self):
        # The search aborts by unwinding a half-finished tree; the board
        # must come back exactly.
        board = Board()
        root = board.to_fen()
        for _ in range(10):
            board.make_move(generate_legal_moves(board)[0])
        self.assertEqual(board.history_length, 10)
        board.unwind(0)
        self.assertEqual(board.to_fen(), root)

    def test_incremental_hash_matches_full_recompute(self):
        # The Zobrist key is updated incrementally in make_move; a random
        # game compared against a from-scratch recompute catches any drift.
        board = Board()
        rng = random.Random(7)
        for _ in range(80):
            board.make_move(rng.choice(generate_legal_moves(board)))
            self.assertEqual(board.hash, board.compute_hash(), msg=board.to_fen())

    def test_null_move_roundtrip(self):
        board = Board("r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1")
        before, hash_before = board.to_fen(), board.hash
        board.make_null_move()
        self.assertNotEqual(board.to_fen(), before)
        board.unmake_move()
        self.assertEqual(board.to_fen(), before)
        self.assertEqual(board.hash, hash_before)


if __name__ == "__main__":
    unittest.main()
