"""Extract piece templates from one screenshot + its FEN.

Template matching is only as good as its templates: the glyphs must be
the exact GUI, theme and piece set in use. The most reliable source is
your own screen, so calibration is a local one-shot:

1. Show a known position in the GUI with the theme you want.
2. Save a screenshot of the board region as PNG.
3. Run:  python3 main.py calibrate --image shot.png --fen "<FEN>" \\
            --theme chesscom-neo --out pieces/

One PNG per piece is written to ``pieces/<theme>/``, ready for
``recognize`` (which auto-detects the theme). Repeat per theme. The
tool never needs the internet and never leaves your machine.
"""

from pathlib import Path

from engine.board import Board
from engine.core import make_square

from .image import save_png
from .locate import find_board_bbox


def calibrate(image, fen, out_dir, theme="default", bbox=None, flipped=False, overwrite=False):
    """Save per-square piece crops as templates; returns a count summary."""
    board = Board(fen)  # validates the FEN before writing anything
    bbox = bbox if bbox is not None else find_board_bbox(image)
    if bbox is None:
        raise ValueError("no chessboard found in the image")

    region = image.crop(*bbox)
    cell_w = region.width / 8
    cell_h = region.height / 8
    out = Path(out_dir) / theme
    out.mkdir(parents=True, exist_ok=True)

    saved = {}
    for row in range(8):
        for col in range(8):
            file = 7 - col if flipped else col
            rank = row if flipped else 7 - row
            piece = board.squares[make_square(file, rank)]
            if piece is None:
                continue

            code = ("w" if piece.isupper() else "b") + piece.upper()
            target = out / f"{code}.png"
            if target.exists() and not overwrite:
                continue  # first sample wins; keeps calibration deterministic

            cell = region.crop(int(col * cell_w), int(row * cell_h),
                               int((col + 1) * cell_w), int((row + 1) * cell_h))
            save_png(cell, target)
            saved[code] = saved.get(code, 0) + 1

    return saved
