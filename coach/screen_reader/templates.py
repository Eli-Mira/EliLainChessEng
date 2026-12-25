"""Load piece templates from a directory of PNGs.

Two layouts are supported:

    pieces/wP.png ...                  one theme (implicitly "default")
    pieces/chesscom-neo/wP.png         one subdirectory per theme
    pieces/chesscom-classic/wP.png

File names are ``wP.png``, ``bK.png`` ...: side letter + piece letter.
Each image is the piece glyph on a uniform background (or a transparent
PNG). The glyph mask is resampled to the shared occupancy grid, so one
template set works at any board size.

Multi-theme packs exist because a GUI's piece art changes with the
board theme: recognition matches the whole pack at once and reports
which theme won, so a board displayed in any calibrated theme is read
correctly. Templates should be produced with ``calibrate`` from the
user's own screen -- piece art belongs to whoever made it.
"""

from pathlib import Path
from typing import NamedTuple

from .features import binarize, cell_mask, glyph_tone, normalize_mask
from .image import load_png

PIECE_LETTERS = "PNBRQK"
DEFAULT_THEME = "default"


class PieceTemplate(NamedTuple):
    code: str     # 'wP', 'bK', ...
    color: str    # 'w' or 'b'
    theme: str
    mask: tuple   # flat normalized occupancy mask
    tone: float = 0.0  # mean luminance of the glyph pixels


def _load_theme(directory, theme):
    templates = []
    for path in sorted(Path(directory).glob("*.png")):
        code = path.stem
        if len(code) != 2 or code[0] not in "wb" or code[1].upper() not in PIECE_LETTERS:
            continue
        image = load_png(path)
        inner, mask = cell_mask(image)
        shape = binarize(normalize_mask(mask))
        tone = glyph_tone(inner, mask)
        templates.append(PieceTemplate(code, code[0], theme, shape, tone))

    if not templates:
        raise ValueError(
            f"no piece templates found in {directory} (expected wP.png ... bK.png)")
    return templates


def load_template_sets(directory):
    """Every theme in a template directory: {theme: [PieceTemplate, ...]}."""
    directory = Path(directory)
    themes = {}
    if directory.is_dir():
        for child in sorted(directory.iterdir()):
            if child.is_dir() and any(child.glob("*.png")):
                themes[child.name] = _load_theme(child, child.name)
    if not themes:
        themes[DEFAULT_THEME] = _load_theme(directory, DEFAULT_THEME)
    return themes


def load_templates(directory):
    """Flattened list of templates across every theme found."""
    templates = []
    for theme_templates in load_template_sets(directory).values():
        templates.extend(theme_templates)
    return templates
