"""Zobrist hashing: one random 64-bit key per (piece, square) and state.

XOR-ing keys in and out as moves are made gives an incremental
transposition-table key: two positions with identical placement, side
to move, castling rights and en-passant file hash equal, with a
collision probability negligible at 64 bits. The keys are seeded so
runs are reproducible (essential for debugging and tests).
"""

import random

_rng = random.Random(20261223)

# Indexed by piece character ('P'..'k') and 0x88 square.
PIECE_KEYS = {
    code: [_rng.getrandbits(64) for _ in range(128)]
    for code in "PNBRQKpnbrqk"
}

SIDE_KEY = _rng.getrandbits(64)

_CASTLE_KEYS = [_rng.getrandbits(64) for _ in range(4)]

EP_FILE_KEYS = [_rng.getrandbits(64) for _ in range(8)]


def castling_hash(castling):
    """XOR of the keys of the castling-rights bits that are set."""
    key = 0
    for bit in range(4):
        if castling & (1 << bit):
            key ^= _CASTLE_KEYS[bit]
    return key
