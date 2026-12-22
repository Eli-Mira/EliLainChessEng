"""Image codec and pixel helper tests."""

import tempfile
import unittest
from pathlib import Path

from coach.screen_reader.image import Image, load_png, save_png


class ImageTests(unittest.TestCase):
    def roundtrip(self, image):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.png"
            save_png(image, path)
            return load_png(path)

    def test_png_roundtrip_rgb(self):
        image = Image(3, 2)
        image.set(0, 0, (255, 0, 0))
        image.set(2, 1, (0, 128, 255))
        loaded = self.roundtrip(image)
        self.assertEqual((loaded.width, loaded.height), (3, 2))
        self.assertEqual(loaded.get(0, 0), (255, 0, 0))
        self.assertEqual(loaded.get(2, 1), (0, 128, 255))
        self.assertEqual(loaded.get(1, 0), (0, 0, 0))

    def test_png_roundtrip_rgba_keeps_alpha(self):
        image = Image(2, 1, alpha=bytearray([255, 0]))
        image.set(0, 0, (10, 20, 30))
        image.set(1, 0, (40, 50, 60))
        loaded = self.roundtrip(image)
        self.assertEqual(loaded.alpha, bytearray([255, 0]))
        self.assertEqual(loaded.get(1, 0), (40, 50, 60))

    def test_crop(self):
        image = Image(4, 4)
        for y in range(4):
            for x in range(4):
                image.set(x, y, (x * 10, y * 10, 0))
        cropped = image.crop(1, 2, 3, 4)
        self.assertEqual((cropped.width, cropped.height), (2, 2))
        self.assertEqual(cropped.get(0, 0), (10, 20, 0))
        self.assertEqual(cropped.get(1, 1), (20, 30, 0))

    def test_rejects_non_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.png"
            path.write_bytes(b"not a png")
            with self.assertRaises(ValueError):
                load_png(path)

    def test_rejects_absurd_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "huge.png"
            save_png(Image(2, 2), path)
            data = bytearray(path.read_bytes())
            data[16:20] = (50_000).to_bytes(4, "big")  # IHDR width
            data[20:24] = (50_000).to_bytes(4, "big")  # IHDR height
            path.write_bytes(bytes(data))
            with self.assertRaises(ValueError):
                load_png(path)

    def test_rejects_truncated_pixel_data(self):
        # Header claims 4x4 but the IDAT only holds a 2x2 image.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "short.png"
            save_png(Image(2, 2), path)
            data = bytearray(path.read_bytes())
            data[16:20] = (4).to_bytes(4, "big")
            data[20:24] = (4).to_bytes(4, "big")
            path.write_bytes(bytes(data))
            with self.assertRaises(ValueError):
                load_png(path)


if __name__ == "__main__":
    unittest.main()
