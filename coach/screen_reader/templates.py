"""Load piece templates from a directory of PNGs.

File names follow ``wP.png``, ``bK.png`` ...: side letter + piece letter.
Each image is the piece glyph on a uniform background (or a transparent
PNG). The glyph's mask is resampled to the shared occupancy grid, so the
same template set works at any board size.
"""

from pathlib import Path
from typing import NamedTuple

from .features import alpha_mask, binarize, normalize_mask
from .image import load_png

PIECE_LETTERS = "PNBRQK"


class PieceTemplate(NamedTuple):
    code: str     # 'wP', 'bK', ...
    color: str    # 'w' or 'b'
    mask: tuple   # flat normalized occupancy mask


def load_templates(directory):
    directory = Path(directory)
    templates = []
    for path in sorted(directory.glob("*.png")):
        code = path.stem
        if len(code) != 2 or code[0] not in "wb" or code[1].upper() not in PIECE_LETTERS:
            continue
        image = load_png(path)
        mask = binarize(normalize_mask(alpha_mask(image)))
        templates.append(PieceTemplate(code, code[0], mask))

    if not templates:
        raise ValueError(
            f"no piece templates found in {directory} (expected wP.png ... bK.png)")
    return templates
