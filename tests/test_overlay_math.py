"""Overlay geometry tests (headless -- no display needed)."""

import unittest

from coach.overlay.overlay import Arrow, HeadlessOverlay, square_center
from engine.core import parse_square

BBOX = (0, 0, 320, 320)  # 8x8 board, 40 px cells


class SquareCenterTests(unittest.TestCase):
    def test_a1_is_bottom_left_when_not_flipped(self):
        self.assertEqual(square_center(BBOX, parse_square("a1")), (20.0, 300.0))

    def test_h8_is_top_right_when_not_flipped(self):
        self.assertEqual(square_center(BBOX, parse_square("h8")), (300.0, 20.0))

    def test_e4_is_central(self):
        self.assertEqual(square_center(BBOX, parse_square("e4")), (180.0, 180.0))

    def test_a1_is_top_right_when_flipped(self):
        self.assertEqual(square_center(BBOX, parse_square("a1"), flipped=True), (300.0, 20.0))

    def test_non_zero_bbox_origin(self):
        bbox = (100, 50, 420, 370)
        self.assertEqual(square_center(bbox, parse_square("a1")), (120.0, 350.0))


class HeadlessOverlayTests(unittest.TestCase):
    def test_records_arrows(self):
        overlay = HeadlessOverlay()
        arrows = [Arrow(parse_square("e2"), parse_square("e4"))]
        overlay.set_arrows(arrows)
        self.assertEqual(overlay.arrows, arrows)
        overlay.run()  # no-op, must not raise


if __name__ == "__main__":
    unittest.main()
