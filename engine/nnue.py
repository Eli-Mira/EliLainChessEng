"""Tiny NNUE: 768 piece-square features -> 16 hidden -> 1, in C and Python.

NNUE ("efficiently updatable neural network") replaces the hand-written
evaluation with a small net whose first layer is cheap to update when a
piece moves. This implementation keeps the spirit (sparse piece-square
features, ReLU hidden layer) but is intentionally small: it is the
pipeline, not a Stockfish-class net.

Two interchangeable backends evaluate the same weights:
- a pure-Python reference (readable, used by tests),
- a C shared library loaded with ctypes (the fast path).
"""

import ctypes
import json
import subprocess
import sys
from pathlib import Path

from .core import BOARD_SQUARES, WHITE

INPUT_SIZE = 768      # 12 piece codes x 64 squares
HIDDEN_SIZE = 16

PIECE_ORDER = "PNBRQKpnbrqk"
PIECE_INDEX = {code: index for index, code in enumerate(PIECE_ORDER)}

# 0x88 square -> 0..63 index (rank * 8 + file)
SQ64 = [-1] * 128
for _rank in range(8):
    for _file in range(8):
        SQ64[_rank * 16 + _file] = _rank * 8 + _file

# The net predicts pawns; the engine speaks centipawns.
SCORE_SCALE = 100.0


def features(board):
    """Active input indices for a position, from White's perspective."""
    active = []
    squares = board.squares
    for sq in BOARD_SQUARES:
        piece = squares[sq]
        if piece is not None:
            active.append(PIECE_INDEX[piece] * 64 + SQ64[sq])
    return active


class Weights:
    def __init__(self, w1, b1, w2, b2):
        self.w1 = w1  # hidden x input
        self.b1 = b1
        self.w2 = w2
        self.b2 = b2

    @property
    def hidden(self):
        return len(self.b1)

    @classmethod
    def load(cls, path):
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return cls(data["w1"], data["b1"], data["w2"], data["b2"])

    def save(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"input": INPUT_SIZE, "hidden": self.hidden,
                       "w1": self.w1, "b1": self.b1,
                       "w2": self.w2, "b2": self.b2}, f)


def eval_python(weights, active):
    """Reference implementation -- deliberately plain."""
    out = weights.b2
    for h in range(weights.hidden):
        row = weights.w1[h]
        total = weights.b1[h]
        for f in active:
            total += row[f]
        if total > 0:
            out += weights.w2[h] * total
    return out


# ----------------------------------------------------------------------
# C backend
# ----------------------------------------------------------------------

def _resource_root():
    """Project root on disk, or PyInstaller's unpacked _MEIPASS dir."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent.parent


def resolve_resource(path):
    """Resolve a bundled resource path (handles relative paths & frozen exe)."""
    candidate = Path(path)
    if candidate.is_absolute() or candidate.exists():
        return candidate
    bundled = _resource_root() / candidate
    if bundled.exists():
        return bundled
    return candidate


_ROOT = _resource_root()
_SOURCE = _ROOT / "nnue" / "nnue.c"
_LIB_NAME = "_nnue.dll" if sys.platform == "win32" else "_nnue.so"
_LIBRARY = Path(__file__).resolve().parent / _LIB_NAME
_lib = None


def _build_library():
    if not _SOURCE.exists():
        raise RuntimeError(f"NNUE C source not found: {_SOURCE}")
    cmd = ["gcc", "-O3", "-shared"]
    if sys.platform != "win32":
        cmd.append("-fPIC")
    cmd.extend([str(_SOURCE), "-o", str(_LIBRARY)])
    if sys.platform != "win32":
        cmd.append("-lm")
    try:
        subprocess.run(cmd, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            f"could not build the NNUE C library (gcc needed): {error}") from error


def _load_library():
    global _lib
    if _lib is not None:
        return _lib
    need_build = not _LIBRARY.exists()
    if not need_build and _SOURCE.exists():
        need_build = _LIBRARY.stat().st_mtime < _SOURCE.stat().st_mtime
    if need_build:
        _build_library()

    lib = ctypes.CDLL(str(_LIBRARY))
    lib.nnue_create.restype = ctypes.c_void_p
    lib.nnue_create.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.nnue_free.argtypes = [ctypes.c_void_p]
    lib.nnue_set_weights.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_float), ctypes.POINTER(ctypes.c_float),
        ctypes.POINTER(ctypes.c_float), ctypes.c_float,
    ]
    lib.nnue_eval.restype = ctypes.c_float
    lib.nnue_eval.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int), ctypes.c_int]
    _lib = lib
    return lib


class CBackend:
    def __init__(self, weights):
        lib = _load_library()
        self._lib = lib
        self._handle = lib.nnue_create(INPUT_SIZE, weights.hidden)

        flat_w1 = [value for row in weights.w1 for value in row]
        self._w1 = (ctypes.c_float * len(flat_w1))(*flat_w1)
        self._b1 = (ctypes.c_float * len(weights.b1))(*weights.b1)
        self._w2 = (ctypes.c_float * len(weights.w2))(*weights.w2)
        lib.nnue_set_weights(self._handle, self._w1, self._b1, self._w2,
                             ctypes.c_float(weights.b2))

    def eval(self, active):
        array = (ctypes.c_int * len(active))(*active)
        return float(self._lib.nnue_eval(self._handle, array, len(active)))

    def close(self):
        if self._handle:
            self._lib.nnue_free(self._handle)
            self._handle = None


class Net:
    def __init__(self, weights, backend="auto"):
        self.weights = weights
        self._c = None
        self.backend = "python"
        if backend == "c":
            self._c = CBackend(weights)
            self.backend = "c"
        elif backend == "auto":
            try:
                self._c = CBackend(weights)
                self.backend = "c"
            except (OSError, RuntimeError):
                # No compatible native library / gcc on this host: use the
                # pure-Python reference instead of crashing the engine.
                self._c = None
                self.backend = "python"

    def eval(self, active):
        if self._c is not None:
            return self._c.eval(active)
        return eval_python(self.weights, active)

    def close(self):
        if self._c is not None:
            self._c.close()
            self._c = None


# ----------------------------------------------------------------------
# Active net (what eval.py consults)
# ----------------------------------------------------------------------

_current = None
_current_path = None


def load(path, backend="auto"):
    global _current, _current_path
    resolved = resolve_resource(path)
    weights = Weights.load(resolved)
    net = Net(weights, backend)
    clear()
    _current = net
    _current_path = str(resolved)
    return _current


def clear():
    global _current, _current_path
    if _current is not None:
        _current.close()
    _current = None
    _current_path = None


def is_loaded():
    return _current is not None


def status():
    """Return a short dict describing the active NNUE state."""
    if _current is None:
        return {"loaded": False, "backend": None, "path": None}
    return {"loaded": True, "backend": _current.backend, "path": _current_path}


def evaluate(board):
    """Engine score in centipawns, or None when no net is loaded.

    The net sees White's perspective; negamax wants the side to move's,
    so the sign flips for Black.
    """
    if _current is None:
        return None
    value = _current.eval(features(board)) * SCORE_SCALE
    score = int(round(value))
    return score if board.side_to_move == WHITE else -score
