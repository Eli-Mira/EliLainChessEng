"""Voice-coach tip tests: templates, rewriter injection, fallbacks."""

import unittest

from coach.voice.tips import MoveContext, generate_tip, template_tip


def context(**overrides):
    values = dict(fen="", best_move="g1f3", score=40, mate_in=None, previous_score=None)
    values.update(overrides)
    return MoveContext(**values)


class TipTests(unittest.TestCase):
    def test_mate_tip(self):
        tip = template_tip(context(best_move="a1a8", score=99_999, mate_in=1))
        self.assertIn("forced mate in 1", tip)
        self.assertIn("a1a8", tip)

    def test_big_swing_is_called_out(self):
        tip = template_tip(context(score=200, previous_score=-100))
        self.assertIn("Big opportunity", tip)

    def test_quiet_move(self):
        tip = template_tip(context())
        self.assertIn("g1f3", tip)

    def test_rewriter_is_used(self):
        tip = generate_tip(context(), rewriter=lambda draft: "REWRITTEN: " + draft)
        self.assertTrue(tip.startswith("REWRITTEN: "))

    def test_broken_rewriter_falls_back_to_template(self):
        def boom(draft):
            raise RuntimeError("offline")

        self.assertEqual(generate_tip(context(), rewriter=boom), template_tip(context()))


if __name__ == "__main__":
    unittest.main()
