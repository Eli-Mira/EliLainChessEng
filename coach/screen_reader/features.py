"""Turn a cell image into a normalized occupancy mask.

Piece recognition compares *shapes*, not colours: a piece is whatever
differs from the square's background colour, resampled onto a fixed
grid. That makes matching independent of the board theme and of the
piece set's palette, and it stays cheap in pure Python.
"""

from .image import color_distance

GRID = 12  # occupancy grid per cell: a good balance of detail vs noise


def background_color(image):
    """Corner pixel -- both board cells and template sheets are uniform
    around the glyph, so a corner is always background."""
    return image.get(0, 0)


def occupancy_mask(image, background, tolerance=60):
    """2D list of bools: True where the pixel differs from background."""
    mask = []
    for y in range(image.height):
        row = [color_distance(image.get(x, y), background) > tolerance
               for x in range(image.width)]
        mask.append(row)
    return mask


def alpha_mask(image, threshold=128):
    """Mask from the alpha channel when the PNG has one, else occupancy."""
    if image.alpha is None:
        return occupancy_mask(image, background_color(image))
    w = image.width
    return [[image.alpha[y * w + x] >= threshold for x in range(w)]
            for y in range(image.height)]


def normalize_mask(mask, grid=GRID):
    """Resample a bool mask to grid x grid occupancy fractions (area avg)."""
    height = len(mask)
    width = len(mask[0]) if height else 0
    out = [[0.0] * grid for _ in range(grid)]
    if not height or not width:
        return out

    for gy in range(grid):
        y0 = gy * height // grid
        y1 = max(y0 + 1, (gy + 1) * height // grid)
        for gx in range(grid):
            x0 = gx * width // grid
            x1 = max(x0 + 1, (gx + 1) * width // grid)
            total = filled = 0
            for y in range(y0, y1):
                row = mask[y]
                for x in range(x0, x1):
                    total += 1
                    if row[x]:
                        filled += 1
            out[gy][gx] = filled / total if total else 0.0
    return out


def binarize(fractions, threshold=0.25):
    """Flatten the fraction grid into a flat tuple of bools."""
    return tuple(value >= threshold for row in fractions for value in row)


def iou(a, b):
    """Intersection over union of two flat bool sequences."""
    intersection = union = 0
    for x, y in zip(a, b):
        if x or y:
            union += 1
            if x and y:
                intersection += 1
    return intersection / union if union else 0.0
