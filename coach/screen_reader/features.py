"""Turn a cell image into a normalized occupancy mask.

Piece recognition compares *shapes*, not colours: a piece is whatever
differs from the square's background colour, resampled onto a fixed
grid. That makes matching independent of the board theme and of the
piece set's palette, and it stays cheap in pure Python.

Real screens are messier than flat-colour UI art: wooden boards have
grain, squares have gridlines and shadows, and GUIs draw file/rank
labels inside edge squares. The background is therefore estimated from
the cell's four corners (where the square colour sits, not the centred
glyph) and the outer border of each cell is trimmed before masking.
"""

from collections import Counter

from .image import color_distance, luminance

GRID = 12  # occupancy grid per cell: a good balance of detail vs noise
TRIM_FRACTION = 0.08  # outer margin dropped from each cell
CORNER_PATCH = 0.22   # fraction of the cell sampled at each corner
COLOR_BUCKET = 32     # coarse colour bins for finding the dominant colour


def trim_border(image, fraction=TRIM_FRACTION):
    """Crop the outer margin of a cell (gridlines, shadows, labels)."""
    if fraction <= 0 or image.width < 4 or image.height < 4:
        return image
    mx = int(image.width * fraction)
    my = int(image.height * fraction)
    if mx * 2 >= image.width or my * 2 >= image.height:
        return image
    return image.crop(mx, my, image.width - mx, image.height - my)


def background_color(image):
    """Dominant colour of the four corner patches of a cell.

    Corners hold the square's background, not the centred glyph, so the
    most common colour there is the square colour -- even on textured
    wood and even when a large glyph (king/queen) fills the middle.
    """
    w, h = image.width, image.height
    pw = max(1, int(w * CORNER_PATCH))
    ph = max(1, int(h * CORNER_PATCH))
    step = max(1, min(w, h) // 48)
    counts = Counter()
    totals = {}
    for x0, y0 in ((0, 0), (w - pw, 0), (0, h - ph), (w - pw, h - ph)):
        for y in range(y0, min(h, y0 + ph), step):
            for x in range(x0, min(w, x0 + pw), step):
                p = image.get(x, y)
                key = (p[0] // COLOR_BUCKET, p[1] // COLOR_BUCKET, p[2] // COLOR_BUCKET)
                counts[key] += 1
                acc = totals.setdefault(key, [0, 0, 0, 0])
                acc[0] += p[0]
                acc[1] += p[1]
                acc[2] += p[2]
                acc[3] += 1
    if not counts:
        return image.get(0, 0)
    r, g, b, n = totals[counts.most_common(1)[0][0]]
    return (r // n, g // n, b // n)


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
        return occupancy_mask(trim_border(image), background_color(image))
    w = image.width
    return [[image.alpha[y * w + x] >= threshold for x in range(w)]
            for y in range(image.height)]


def cell_mask(cell):
    """(image, occupancy mask) for one board cell or template crop.

    Opaque images get their border trimmed and are masked against the
    corner-estimated square colour. Transparent PNGs use their alpha
    channel as-is.
    """
    if cell.alpha is not None:
        return cell, alpha_mask(cell)
    background = background_color(cell)
    inner = trim_border(cell)
    return inner, occupancy_mask(inner, background)


def glyph_tone(image, mask):
    """Mean luminance of the pixels the mask marks as glyph."""
    total = count = 0
    for y in range(image.height):
        row = mask[y]
        for x in range(image.width):
            if row[x]:
                total += luminance(image.get(x, y))
                count += 1
    return total / count if count else 0.0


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
