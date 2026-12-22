"""Grab a screen region (Windows-first, optional dependencies).

mss is preferred (fast, cross-platform); Pillow's ImageGrab is the
fallback. Both are optional imports so the rest of the pipeline keeps
working on saved screenshots without either installed.
"""

from .image import Image


def capture_region(x, y, width, height):
    """Return an Image of the given screen rectangle."""
    try:
        import mss
    except ImportError:
        mss = None

    if mss is not None:
        with mss.mss() as sct:
            shot = sct.grab({"left": x, "top": y, "width": width, "height": height})
            data = shot.bgra  # BGRA byte order
        image = Image(width, height)
        for i in range(width * height):
            r, g, b = data[i * 4 + 2], data[i * 4 + 1], data[i * 4]
            image.pixels[i * 3:i * 3 + 3] = bytes((r, g, b))
        return image

    try:
        from PIL import ImageGrab
    except ImportError:
        raise RuntimeError(
            "screen capture needs 'mss' or 'Pillow' (pip install mss) -- "
            "or feed a saved PNG through recognize_file instead")

    grab = ImageGrab.grab(bbox=(x, y, x + width, y + height)).convert("RGB")
    return Image(width, height, bytearray(grab.tobytes()))
