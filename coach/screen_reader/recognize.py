"""Screenshot -> FEN.

Pipeline: locate the board -> split it into 8x8 cells -> per cell trim
the border, estimate the square colour from the cell corners, build an
occupancy mask against that colour -> match the mask against the piece
templates (shape IoU, plus a penalty when the observed glyph brightness
disagrees with the template's brightness) -> assemble a FEN.

Castling rights and en passant cannot be seen on a board image, so they
are parameters (the app tracks them from the move history), as is the
side to move and the board orientation.
"""

from typing import NamedTuple

from .features import binarize, cell_mask, glyph_tone, iou, normalize_mask
from .locate import find_board_bbox
from .templates import load_templates

# A cell needs at least this many "on" grid buckets to hold a piece.
MIN_PIECE_BUCKETS = 6
# Below this IoU the best match is treated as an unknown artefact.
MIN_CONFIDENCE = 0.30
# Weight of the brightness difference (0..1) between cell and template.
# Small enough that shape always wins, big enough to break w/b ties even
# when a dark piece sits on a dark square.
TONE_WEIGHT = 0.5


class Recognition(NamedTuple):
    fen: str
    pieces: list        # 64 entries, index rank*8+file, 'P'..'k' or None
    flipped: bool
    theme: str | None   # template theme that matched most squares
    confidence: float


def _classify(cell, templates):
    """Best template for a cell: (code, theme, iou) or (None, theme, iou)."""
    inner, mask = cell_mask(cell)
    shape = binarize(normalize_mask(mask))
    if sum(shape) < MIN_PIECE_BUCKETS:
        return None, None, 0.0

    tone = glyph_tone(inner, mask)

    best_code, best_theme, best_iou, best_distance = None, None, 0.0, float("inf")
    for template in templates:
        overlap = iou(shape, template.mask)
        distance = 1.0 - overlap + abs(tone - template.tone) / 255.0 * TONE_WEIGHT
        if distance < best_distance:
            best_code, best_theme = template.code, template.theme
            best_distance, best_iou = distance, overlap

    if best_iou < MIN_CONFIDENCE:
        return None, best_theme, best_iou
    return best_code, best_theme, best_iou


def _build_fen(pieces, side_to_move, castling, halfmove, fullmove):
    rows = []
    for rank in range(7, -1, -1):
        row, empty = "", 0
        for file in range(8):
            piece = pieces[rank * 8 + file]
            if piece is None:
                empty += 1
            else:
                if empty:
                    row += str(empty)
                    empty = 0
                row += piece
        if empty:
            row += str(empty)
        rows.append(row)
    return "/".join(rows) + f" {side_to_move} {castling} - {halfmove} {fullmove}"


def recognize(image, templates, flipped=False, bbox=None, theme=None,
              side_to_move="w", castling="-", halfmove=0, fullmove=1):
    """Image -> Recognition.

    ``theme`` restricts matching to one template theme; when omitted the
    theme that matches the most squares wins (a board is drawn in one
    theme, so per-square votes are a reliable selector).
    """
    if theme is not None:
        templates = [t for t in templates if t.theme == theme]
        if not templates:
            raise ValueError(f"no templates for theme {theme!r}")

    bbox = bbox if bbox is not None else find_board_bbox(image)
    if bbox is None:
        raise ValueError("no chessboard found in the image")

    board = image.crop(*bbox)
    cell_w = board.width / 8
    cell_h = board.height / 8
    if cell_w < 8 or cell_h < 8:
        raise ValueError(f"board region too small ({board.width}x{board.height})")

    pieces = [None] * 64
    scores = []
    theme_votes = {}
    for row in range(8):
        for col in range(8):
            cell = board.crop(int(col * cell_w), int(row * cell_h),
                              int((col + 1) * cell_w), int((row + 1) * cell_h))
            file = 7 - col if flipped else col
            rank = row if flipped else 7 - row
            code, matched_theme, score = _classify(cell, templates)
            scores.append(score)
            if code is not None:
                pieces[rank * 8 + file] = code[1] if code[0] == "w" else code[1].lower()
                theme_votes[matched_theme] = theme_votes.get(matched_theme, 0) + 1

    fen = _build_fen(pieces, side_to_move, castling, halfmove, fullmove)
    confidence = sum(scores) / len(scores)
    detected_theme = max(theme_votes, key=theme_votes.get) if theme_votes else None
    return Recognition(fen, pieces, flipped, detected_theme, confidence)


def recognize_file(path, templates, **kwargs):
    from .image import load_png
    return recognize(load_png(path), templates, **kwargs)
