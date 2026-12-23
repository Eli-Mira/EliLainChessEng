"""Strength limiting tests: monotonic Elo mapping and mistake selection."""

import random
import unittest

from engine.board import Board
from engine.core import Move, parse_square
from engine.movegen import generate_legal_moves
from engine.search import search
from engine.strength import MAX_ELO, MIN_ELO, choose_move, from_elo


class FakeRng:
    """Deterministic dice: forces (or forbids) a blunder attempt."""

    def __init__(self, value):
        self.value = value

    def random(self):
        return self.value

    def choices(self, population, weights=None, k=1):
        return [population[0]]


def fake_scores():
    return [
        (100, Move(parse_square("e2"), parse_square("e4"))),
        (60, Move(parse_square("d2"), parse_square("d4"))),
        (-150, Move(parse_square("a2"), parse_square("a3"))),
    ]


class MappingTests(unittest.TestCase):
    def test_clamped(self):
        self.assertEqual(from_elo(100).elo, MIN_ELO)
        self.assertEqual(from_elo(9999).elo, MAX_ELO)

    def test_monotonic(self):
        weak, middle, strong = from_elo(500), from_elo(1500), from_elo(2800)
        self.assertLessEqual(weak.depth_cap, middle.depth_cap)
        self.assertLessEqual(middle.depth_cap, strong.depth_cap)
        self.assertGreater(weak.blunder_rate, middle.blunder_rate)
        self.assertGreater(middle.blunder_rate, strong.blunder_rate)
        self.assertGreater(weak.loss_window, strong.loss_window)
        self.assertGreaterEqual(strong.depth_cap, 4)


class ChooseMoveTests(unittest.TestCase):
    def test_best_move_when_dice_is_lucky(self):
        score, move = choose_move(fake_scores(), from_elo(1500), FakeRng(0.99))
        self.assertEqual(score, 100)
        self.assertEqual(str(move), "e2e4")

    def test_mistake_when_dice_says_so(self):
        score, move = choose_move(fake_scores(), from_elo(500), FakeRng(0.0))
        self.assertNotEqual(str(move), "e2e4")
        # the mistake stays inside the weakest setting's loss window
        self.assertGreaterEqual(score, 100 - from_elo(500).loss_window)

    def test_full_strength_always_best(self):
        _, move = choose_move(fake_scores(), None, FakeRng(0.0))
        self.assertEqual(str(move), "e2e4")

    def test_no_candidate_in_window_falls_back_to_best(self):
        scores = [(100, Move(0, 16)), (10, Move(0, 32))]
        _, move = choose_move(scores, from_elo(2800), FakeRng(0.0))
        # window at max Elo is 50 cp; the alternative is 90 behind
        self.assertEqual(move, scores[0][1])


class SearchStrengthTests(unittest.TestCase):
    def test_depth_is_capped(self):
        board = Board()
        result = search(board, max_depth=8, strength=from_elo(600), rng=random.Random(1))
        self.assertLessEqual(result.depth, from_elo(600).depth_cap)

    def test_move_is_legal_and_reproducible(self):
        def play(seed):
            board = Board()
            return search(board, max_depth=8, strength=from_elo(700),
                          rng=random.Random(seed)).best_move

        first = play(3)
        self.assertEqual(first, play(3))  # same seed -> same choice
        self.assertIn(first, generate_legal_moves(Board()))

    def test_unlimited_plays_best(self):
        board = Board("6k1/5ppp/8/8/8/8/5PPP/R5K1 w - - 0 1")
        result = search(board, max_depth=3)
        self.assertEqual(str(result.best_move), "a1a8")


if __name__ == "__main__":
    unittest.main()
