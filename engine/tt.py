"""Fixed-size transposition table.

A direct-mapped cache: index = key % size. Collisions replace the old
entry, and a wrong hit is impossible because the full 64-bit key is
stored and compared -- a collision just loses information, never
invents it.

Entries are plain tuples to keep allocation cheap in Python:

    (key, depth, score, flag, move)

where flag says whether the stored score is exact, a lower bound
(fail-high) or an upper bound (fail-low).
"""

from typing import NamedTuple


class TTEntry(NamedTuple):
    key: int
    depth: int
    score: int
    flag: int
    move: object  # Move | None


class TranspositionTable:
    EXACT, LOWER, UPPER = 0, 1, 2

    def __init__(self, entries=1 << 18):
        self.size = entries
        self.entries = [None] * entries
        self.probes = 0
        self.hits = 0

    def probe(self, key):
        self.probes += 1
        entry = self.entries[key % self.size]
        if entry is not None and entry.key == key:
            self.hits += 1
            return entry
        return None

    def store(self, key, depth, score, flag, move):
        index = key % self.size
        old = self.entries[index]
        # Depth-preferred replacement: a shallow entry must not evict a
        # deeper one for the same slot.
        if old is None or old.key != key or depth >= old.depth:
            self.entries[index] = TTEntry(key, depth, score, flag, move)

    def clear(self):
        self.entries = [None] * self.size
        self.probes = self.hits = 0
