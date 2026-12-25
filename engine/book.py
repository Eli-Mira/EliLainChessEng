"""Compact built-in opening book (zero dependencies, 0 ms lookups).

Maps FEN board+side+castling prefixes to lists of (uci_move, weight, name)
covering principled classical lines so the engine plays instantly and with
natural variety in the opening.
"""

from __future__ import annotations

import random

from .board import Board
from .movegen import generate_legal_moves

# Each entry is a line of UCI moves with an opening name.
_LINES = [
    ("Italian Game", ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "f8c5", "c2c3", "g8f6", "d2d3"]),
    ("Two Knights Defense", ["e2e4", "e7e5", "g1f3", "b8c6", "f1c4", "g8f6", "d2d3", "f8c5"]),
    ("Ruy Lopez", ["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5a4", "g8f6", "e1g1"]),
    ("Scotch Game", ["e2e4", "e7e5", "g1f3", "b8c6", "d2d4", "e5d4", "f3d4", "g8f6"]),
    ("Petrov Defense", ["e2e4", "e7e5", "g1f3", "g8f6", "f3e5", "d7d6", "e5f3", "f6e4"]),
    ("Sicilian Open", ["e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4", "f3d4", "g8f6", "b1c3"]),
    ("Sicilian Najdorf", ["e2e4", "c7c5", "g1f3", "d7d6", "d2d4", "c5d4", "f3d4", "g8f6", "b1c3", "a7a6"]),
    ("Sicilian Sveshnikov", ["e2e4", "c7c5", "g1f3", "b8c6", "d2d4", "c5d4", "f3d4", "g8f6", "b1c3"]),
    ("French Defense", ["e2e4", "e7e6", "d2d4", "d7d5", "b1c3", "g8f6"]),
    ("French Advance", ["e2e4", "e7e6", "d2d4", "d7d5", "e4e5", "c7c5", "c2c3", "b8c6"]),
    ("Caro-Kann Defense", ["e2e4", "c7c6", "d2d4", "d7d5", "b1c3", "d5e4", "c3e4", "c8f5"]),
    ("Scandinavian Defense", ["e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5a5", "d2d4"]),
    ("Queen's Gambit Declined", ["d2d4", "d7d5", "c2c4", "e7e6", "b1c3", "g8f6", "c1g5"]),
    ("Queen's Gambit Accepted", ["d2d4", "d7d5", "c2c4", "d5c4", "g1f3", "g8f6", "e2e3"]),
    ("Slav Defense", ["d2d4", "d7d5", "c2c4", "c7c6", "g1f3", "g8f6", "b1c3"]),
    ("London System", ["d2d4", "d7d5", "g1f3", "g8f6", "c1f4", "e7e6", "e2e3", "f8d6"]),
    ("King's Indian Defense", ["d2d4", "g8f6", "c2c4", "g7g6", "b1c3", "f8g7", "e2e4", "d7d6"]),
    ("Nimzo-Indian Defense", ["d2d4", "g8f6", "c2c4", "e7e6", "b1c3", "f8b4", "e2e3"]),
    ("English Opening", ["c2c4", "e7e5", "b1c3", "g8f6", "g1f3", "b8c6"]),
    ("Reti Opening", ["g1f3", "d7d5", "c2c4", "e7e6", "g2g3", "g8f6"]),
]


def _key(board: Board) -> str:
    parts = board.to_fen().split()
    return " ".join(parts[:3])


def _build_book():
    table: dict[str, dict[str, list[str]]] = {}
    for name, moves in _LINES:
        b = Board()
        for uci in moves:
            k = _key(b)
            entry = table.setdefault(k, {})
            entry.setdefault(uci, []).append(name)
            matched = next((m for m in generate_legal_moves(b) if str(m) == uci), None)
            if matched is None:
                break
            b.make_move(matched)
    return table


_BOOK = _build_book()


def lookup(board: Board, rng: random.Random | None = None, preferred_style: str = "normal"):
    """Return ``(Move, opening_name)`` if ``board`` is in book, else ``(None, None)``."""
    entries = _BOOK.get(_key(board))
    if not entries:
        return None, None
    rng = rng or random.Random()
    choices = list(entries.items())
    weights = [len(names) for _, names in choices]
    if preferred_style == "solid":
        # Slightly prefer quiet solid moves (d4/c4/Nf3/e6/c6).
        weights = [
            w + (2 if uci in ("d2d4", "c2c4", "g1f3", "e7e6", "c7c6", "c1f4") else 0)
            for (uci, _), w in zip(choices, weights)
        ]
    elif preferred_style == "aggressive":
        # Slightly prefer sharp e4 / c5 / d4 lines.
        weights = [
            w + (2 if uci in ("e2e4", "c7c5", "d2d4", "f1c4", "f1b5") else 0)
            for (uci, _), w in zip(choices, weights)
        ]
    uci_choice, names = rng.choices(choices, weights=weights, k=1)[0]
    for move in generate_legal_moves(board):
        if str(move) == uci_choice:
            return move, names[0]
    return None, None


def opening_name(board: Board) -> str | None:
    entries = _BOOK.get(_key(board))
    if not entries:
        return None
    first = next(iter(entries.values()))
    return first[0] if first else None
