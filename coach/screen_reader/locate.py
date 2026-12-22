"""Find the chessboard inside a screenshot.

Orientation caveat: the checkerboard is 180-degree rotation symmetric
(a1 and h8 are both dark), so *which side is at the bottom cannot be
derived from square colours alone*. It is an explicit input (a user
toggle in the app), or it can be inferred later from coordinate labels
or piece layout.
"""

from collections import Counter

from .image import color_distance

# How far a pixel may be from a board colour and still count as board.
COLOR_TOLERANCE = 40


def dominant_colors(image, count=2, step=2):
    """Most frequent colours, sampled sparsely for speed."""
    counter = Counter()
    for y in range(0, image.height, step):
        for x in range(0, image.width, step):
            counter[image.get(x, y)] += 1
    return [color for color, _ in counter.most_common(count)]


def find_board_bbox(image):
    """Bounding box (x0, y0, x1, y1) of the checkerboard region.

    The board is the largest area made of the two most common colours in
    the screenshot (light and dark squares). Best-effort by design: when
    the surrounding UI shares those colours, the caller should pass an
    explicit region instead.
    """
    colors = dominant_colors(image)
    if len(colors) < 2:
        return None

    min_x, min_y = image.width, image.height
    max_x = max_y = -1
    for y in range(image.height):
        for x in range(image.width):
            pixel = image.get(x, y)
            if any(color_distance(pixel, c) <= COLOR_TOLERANCE for c in colors):
                min_x, min_y = min(min_x, x), min(min_y, y)
                max_x, max_y = max(max_x, x), max(max_y, y)

    if max_x < min_x or max_y < min_y:
        return None
    return (min_x, min_y, max_x + 1, max_y + 1)
