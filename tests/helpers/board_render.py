"""Render synthetic chessboard screenshots and template sheets.

Used by the screen-reader tests: if the pipeline can recover a FEN from
a board image it has never seen, the geometry, masking and matching code
are consistent. The glyphs are deliberately distinct geometric shapes;
real piece-set PNGs can be dropped in instead.
"""

from coach.screen_reader.image import Image, save_png
from engine.core import make_square
from pathlib import Path

LIGHT = (240, 217, 181)
DARK = (181, 136, 99)
SURROUND = (90, 90, 90)
TEMPLATE_BG = (255, 0, 255)

PIECE_TYPES = "PNBRQK"


def shape_mask(kind, u, v):
    """Geometric glyph for a piece type at normalized coordinates [0, 1]."""
    if kind == "P":
        head = (u - 0.5) ** 2 + (v - 0.32) ** 2 < 0.16 ** 2
        body = abs(u - 0.5) < 0.20 and 0.45 < v < 0.62
        base = ((u - 0.5) / 0.30) ** 2 + ((v - 0.78) / 0.09) ** 2 < 1
        return head or body or base
    if kind == "N":
        return 0.15 < v < 0.85 and abs(u - 0.5) < (0.85 - v) * 0.42
    if kind == "B":
        return abs(u - 0.5) + abs(v - 0.5) < 0.33
    if kind == "R":
        return 0.26 < u < 0.74 and 0.16 < v < 0.84 and not (0.44 < u < 0.56 and v > 0.62)
    if kind == "Q":
        radius = ((u - 0.5) ** 2 + (v - 0.45) ** 2) ** 0.5
        return 0.17 < radius < 0.30 or v > 0.78
    if kind == "K":
        return ((abs(u - 0.5) < 0.10 and 0.14 < v < 0.86)
                or (abs(v - 0.38) < 0.10 and 0.18 < u < 0.82))
    return False


def draw_glyph(image, x0, y0, size, kind, color):
    for dy in range(size):
        v = (dy + 0.5) / size
        for dx in range(size):
            u = (dx + 0.5) / size
            if shape_mask(kind, u, v):
                image.set(x0 + dx, y0 + dy, color)


def render_template(kind, color, size=64, background=TEMPLATE_BG):
    image = Image(size, size)
    image.fill(background)
    draw_glyph(image, 0, 0, size, kind, color)
    return image


def save_template_set(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for kind in PIECE_TYPES:
        save_png(render_template(kind, (255, 255, 255)), directory / f"w{kind}.png")
        save_png(render_template(kind, (20, 20, 20)), directory / f"b{kind}.png")


def render_board(board, cell=40, margin=20, flipped=False):
    size = cell * 8
    image = Image(size + 2 * margin, size + 2 * margin)
    image.fill(SURROUND)

    for rank in range(8):
        for file in range(8):
            piece = board.squares[make_square(file, rank)]
            light = (file + rank) % 2 == 1
            col = 7 - file if flipped else file
            row = rank if flipped else 7 - rank
            x0 = margin + col * cell
            y0 = margin + row * cell
            square_color = LIGHT if light else DARK
            for y in range(y0, y0 + cell):
                for x in range(x0, x0 + cell):
                    image.set(x, y, square_color)
            if piece is not None:
                color = (255, 255, 255) if piece.isupper() else (17, 17, 17)
                draw_glyph(image, x0, y0, cell, piece.upper(), color)

    return image
