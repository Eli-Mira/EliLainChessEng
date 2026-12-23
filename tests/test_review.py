"""Review-trainer tests: quality tiers, themes, plans, drills."""

import unittest

from coach.review import (
    QUALITY_BEST,
    QUALITY_BLUNDER,
    QUALITY_GOOD,
    QUALITY_INACCURACY,
    QUALITY_MISTAKE,
    QUALITY_UNKNOWN,
    THEME_CAPTURE,
    THEME_CHECK,
    THEME_DEVELOPMENT,
    THEME_KING_SAFETY,
    THEME_POSITIONING,
    build_review,
    classify_quality,
    classify_theme,
    parse_friendly_move,
    run_drills,
    summarize,
)
from engine.board import Board
from engine.uci import parse_move

START = Board.START_FEN
QUEEN_vs_ROOK = "4k3/8/8/7r/8/8/8/3QK3 w - - 0 1"
KINGS_ONLY = "4k3/8/8/8/8/8/8/4K3 w - - 0 1"
QUEEN_CHECK = "4k3/8/8/8/8/8/8/3QK3 w - - 0 1"
CASTLE_OK = "rnbqk2r/pppppppp/8/8/8/8/PPPPPPPP/RNBQK2R w KQkq - 0 1"
AFTER_E5 = "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"

JOURNAL = [
    {"fen": QUEEN_vs_ROOK, "played": "d1d2", "best": "d1h5", "loss": 350},
    {"fen": START, "played": "a2a3", "best": "g1f3", "loss": 45},
]


class QualityTierTests(unittest.TestCase):
    def test_boundaries(self):
        self.assertEqual(classify_quality(0), QUALITY_BEST)
        self.assertEqual(classify_quality(29), QUALITY_BEST)
        self.assertEqual(classify_quality(30), QUALITY_GOOD)
        self.assertEqual(classify_quality(69), QUALITY_GOOD)
        self.assertEqual(classify_quality(70), QUALITY_INACCURACY)
        self.assertEqual(classify_quality(99), QUALITY_INACCURACY)
        self.assertEqual(classify_quality(100), QUALITY_MISTAKE)
        self.assertEqual(classify_quality(299), QUALITY_MISTAKE)
        self.assertEqual(classify_quality(300), QUALITY_BLUNDER)


class ThemeTests(unittest.TestCase):
    def test_missed_capture(self):
        board = Board(QUEEN_vs_ROOK)
        theme = classify_theme(board, parse_move(board, "d1d2"),
                              parse_move(board, "d1h5"))
        self.assertEqual(theme, THEME_CAPTURE)

    def test_missed_check(self):
        board = Board(QUEEN_CHECK)
        theme = classify_theme(board, parse_move(board, "d1d2"),
                              parse_move(board, "d1d8"))
        self.assertEqual(theme, THEME_CHECK)

    def test_king_safety_castling(self):
        board = Board(CASTLE_OK)
        theme = classify_theme(board, parse_move(board, "a2a3"),
                              parse_move(board, "e1g1"))
        self.assertEqual(theme, THEME_KING_SAFETY)

    def test_development(self):
        board = Board(START)
        theme = classify_theme(board, parse_move(board, "a2a3"),
                              parse_move(board, "g1f3"))
        self.assertEqual(theme, THEME_DEVELOPMENT)

    def test_positioning_fallback(self):
        board = Board(KINGS_ONLY)
        theme = classify_theme(board, parse_move(board, "e1d2"),
                              parse_move(board, "e1e2"))
        self.assertEqual(theme, THEME_POSITIONING)

    def test_material_for_big_loss(self):
        board = Board(KINGS_ONLY)
        theme = classify_theme(board, parse_move(board, "e1d2"),
                              parse_move(board, "e1e2"), loss=400)
        self.assertEqual(theme, "material")


class BuildReviewTests(unittest.TestCase):
    def test_plan_classifies_every_entry(self):
        plan = build_review(JOURNAL)
        self.assertEqual(len(plan), 2)

        first = plan[0]
        self.assertEqual(first.quality, QUALITY_BLUNDER)
        self.assertEqual(first.theme, THEME_CAPTURE)
        self.assertIn("d1h5", first.lesson)

        second = plan[1]
        self.assertEqual(second.quality, QUALITY_GOOD)
        self.assertEqual(second.theme, THEME_DEVELOPMENT)
        self.assertIn("g1f3", second.lesson)

    def test_unparseable_move_is_marked_unknown(self):
        plan = build_review([
            {"fen": START, "played": "z9z9", "best": "g1f3", "loss": 50},
        ])
        self.assertEqual(plan[0].quality, QUALITY_UNKNOWN)
        self.assertIn("g1f3", plan[0].lesson)


class SummarizeTests(unittest.TestCase):
    def test_counts_and_tips(self):
        summary = summarize(build_review(JOURNAL))
        self.assertEqual(summary["count"], 2)
        self.assertEqual(summary["quality"][QUALITY_BLUNDER], 1)
        self.assertEqual(summary["quality"][QUALITY_GOOD], 1)
        self.assertEqual(summary["themes"][THEME_CAPTURE], 1)
        self.assertEqual(summary["themes"][THEME_DEVELOPMENT], 1)
        self.assertTrue(summary["tips"])


class FriendlyMoveTests(unittest.TestCase):
    def test_uci_form(self):
        board = Board(START)
        self.assertEqual(str(parse_friendly_move(board, "e2e4")), "e2e4")

    def test_piece_square_form(self):
        board = Board(START)
        self.assertEqual(str(parse_friendly_move(board, "Nf3")), "g1f3")

    def test_pawn_form(self):
        board = Board(AFTER_E5)
        self.assertEqual(str(parse_friendly_move(board, "d4")), "d2d4")

    def test_queen_move(self):
        board = Board(AFTER_E5)
        self.assertEqual(str(parse_friendly_move(board, "Qh5")), "d1h5")

    def test_invalid_returns_none(self):
        board = Board(START)
        self.assertIsNone(parse_friendly_move(board, "z9"))
        self.assertIsNone(parse_friendly_move(board, "e2e5"))


class DrillTests(unittest.TestCase):
    def test_correct_answers_score(self):
        plan = build_review(JOURNAL)
        answers = iter(["d1h5", "g1f3"])
        said = []
        score = run_drills(plan, ask=lambda prompt: next(answers),
                           say=said.append)
        self.assertEqual(score, 2)
        self.assertTrue(any("Correct" in line for line in said))

    def test_wrong_answer_shows_best(self):
        plan = build_review(JOURNAL)
        answers = iter(["d1d2", "g1f3"])
        said = []
        score = run_drills(plan, ask=lambda prompt: next(answers),
                           say=said.append)
        self.assertEqual(score, 1)
        self.assertTrue(any("d1h5" in line for line in said))


if __name__ == "__main__":
    unittest.main()