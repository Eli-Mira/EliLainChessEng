"""Persistent UCI bridge to the native C11 bitboard core (3-58M nps).

Discovery order:
1. Direct executable next to the project/exe: ``native/elilain_core.exe``
   (or ``elilain_core`` on Linux/macOS).
2. On Windows with WSL2 installed: ``wsl -e <wsl_path>/native/elilain_core``
   launched silently with ``CREATE_NO_WINDOW`` and kept warm in memory.

Falls back cleanly to pure-Python ``engine.search.search`` when no native
binary is available, so the app works identically everywhere.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import book
from .board import Board
from .movegen import generate_legal_moves
from .search import MATE, SearchInfo, SearchResult, search as py_search


def _project_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _to_wsl_path(p: Path) -> str | None:
    drive = p.drive.rstrip(":").lower()
    if not drive:
        return None
    rel = p.as_posix().split(":", 1)[1].lstrip("/")
    return f"/mnt/{drive}/{rel}"


def _find_command() -> list[str] | None:
    """Locate the native bitboard binary as a Popen argv list, or None."""
    env_bin = os.environ.get("ELILAIN_NATIVE_PATH", "").strip()
    if env_bin:
        p = Path(env_bin)
        if p.exists():
            if sys.platform == "win32" and p.suffix.lower() != ".exe":
                if shutil.which("wsl"):
                    wsl_path = _to_wsl_path(p)
                    if wsl_path:
                        return ["wsl", "-e", wsl_path]
            elif os.access(p, os.X_OK):
                return [str(p)]

    roots = [_project_root()]
    win_name = "elilain_core.exe" if sys.platform == "win32" else "elilain_core"
    for r in roots:
        direct = r / "native" / win_name
        if direct.exists() and os.access(direct, os.X_OK):
            return [str(direct)]

    if sys.platform == "win32" and shutil.which("wsl"):
        for r in roots:
            linux_bin = r / "native" / "elilain_core"
            if linux_bin.exists():
                wsl_path = _to_wsl_path(linux_bin)
                if wsl_path:
                    return ["wsl", "-e", wsl_path]
    return None


def _parse_uci_score(tokens: list[str], idx: int) -> int:
    kind = tokens[idx]
    val = int(tokens[idx + 1])
    if kind == "mate":
        return (MATE - val * 2 + 1) if val > 0 else -(MATE + val * 2)
    return val


def _find_legal_move(board: Board, uci: str):
    if not uci or uci == "0000":
        return None
    for mv in generate_legal_moves(board):
        if str(mv) == uci:
            return mv
    return None


class NativeEngine:
    """Thread-safe persistent process handle to the native C11 core."""

    def __init__(self, cmd: list[str]):
        self.cmd = cmd
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    def _ensure(self) -> subprocess.Popen:
        if self._proc is not None and self._proc.poll() is None:
            return self._proc
        kwargs = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.DEVNULL,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(self.cmd, **kwargs)
        proc.stdin.write("uci\n")
        proc.stdin.flush()
        while True:
            line = proc.stdout.readline()
            if not line or line.startswith("uciok"):
                break
        self._proc = proc
        return proc

    def search(
        self,
        board: Board,
        max_depth: int = 8,
        time_limit: float | None = None,
        info=None,
        strength=None,
        multi_pv: int = 1,
        hash_mb: int | None = None,
    ) -> SearchResult:
        fen = board.to_fen()
        with self._lock:
            proc = self._ensure()
            cmds = []
            if hash_mb is not None:
                cmds.append(f"setoption name Hash value {int(hash_mb)}")
            cmds.append(f"setoption name MultiPV value {max(1, min(5, int(multi_pv)))}")
            if strength is not None:
                cmds.append("setoption name UCI_LimitStrength value true")
                cmds.append(f"setoption name UCI_Elo value {int(strength.elo)}")
                cmds.append(f"setoption name CoachBehavior value {strength.behavior}")
            else:
                cmds.append("setoption name UCI_LimitStrength value false")
                cmds.append("setoption name CoachBehavior value normal")
            cmds.append(f"position fen {fen}")
            if time_limit is not None and time_limit > 0:
                cmds.append(f"go depth {int(max_depth)} movetime {int(time_limit * 1000)}")
            else:
                cmds.append(f"go depth {int(max_depth)}")
            proc.stdin.write("\n".join(cmds) + "\n")
            proc.stdin.flush()

            start = time.perf_counter()
            best_uci = None
            last_score = 0
            last_depth = 0
            last_nodes = 0
            last_pv: tuple = ()
            multipv_entries: list[tuple[int, int, object]] = []

            while True:
                line = proc.stdout.readline()
                if not line:
                    self._proc = None
                    raise RuntimeError("native engine exited unexpectedly")
                tokens = line.strip().split()
                if not tokens:
                    continue
                if tokens[0] == "info":
                    d = last_depth
                    sc = last_score
                    nd = last_nodes
                    mpv = 0
                    pv_moves = ()
                    i = 1
                    while i < len(tokens):
                        tok = tokens[i]
                        if tok == "depth" and i + 1 < len(tokens):
                            d = int(tokens[i + 1]); i += 2
                        elif tok == "score" and i + 2 < len(tokens):
                            sc = _parse_uci_score(tokens, i + 1); i += 3
                        elif tok == "nodes" and i + 1 < len(tokens):
                            nd = int(tokens[i + 1]); i += 2
                        elif tok == "multipv" and i + 1 < len(tokens):
                            mpv = int(tokens[i + 1]); i += 2
                        elif tok == "pv":
                            pv_strs = tokens[i + 1:]
                            tmp = Board(fen)
                            parsed = []
                            for mv_s in pv_strs:
                                mv = _find_legal_move(tmp, mv_s)
                                if mv is None:
                                    break
                                parsed.append(mv)
                                tmp.make_move(mv)
                            pv_moves = tuple(parsed)
                            break
                        else:
                            i += 1
                    if mpv > 0 and pv_moves:
                        multipv_entries.append((mpv, sc, pv_moves[0]))
                    else:
                        last_depth, last_score, last_nodes = d, sc, nd
                        if pv_moves:
                            last_pv = pv_moves
                        if info is not None and pv_moves:
                            info(SearchInfo(d, sc, pv_moves[0], nd,
                                            time.perf_counter() - start, pv_moves))
                elif tokens[0] == "bestmove":
                    best_uci = tokens[1] if len(tokens) > 1 else None
                    break

        dt = time.perf_counter() - start
        best_move = _find_legal_move(board, best_uci)
        if best_move is None and last_pv:
            best_move = last_pv[0]
        if multipv_entries:
            multipv_entries.sort(key=lambda x: x[0])
            root_scores = tuple((sc, mv) for _, sc, mv in multipv_entries)
        elif best_move is not None:
            root_scores = ((last_score, best_move),)
        else:
            root_scores = ()
        return SearchResult(best_move, last_score, last_depth, last_nodes, dt, last_pv, root_scores)

    def perft(self, board: Board, depth: int) -> tuple[int, float, float]:
        with self._lock:
            proc = self._ensure()
            proc.stdin.write(f"position fen {board.to_fen()}\nperft {int(depth)}\n")
            proc.stdin.flush()
            while True:
                line = proc.stdout.readline()
                if not line:
                    self._proc = None
                    raise RuntimeError("native engine exited unexpectedly")
                if line.startswith("perft("):
                    # Format: perft(5) = 4865609 (83.2 ms, 58478531 nps)
                    parts = line.replace("(", " ").replace(")", " ").replace(",", " ").split()
                    nodes = int(parts[3])
                    ms = float(parts[4])
                    nps = float(parts[6])
                    return nodes, ms, nps

    def close(self):
        with self._lock:
            if self._proc is not None:
                try:
                    self._proc.stdin.write("quit\n")
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=2)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
                finally:
                    for stream in (self._proc.stdin, self._proc.stdout):
                        if stream is not None:
                            try:
                                stream.close()
                            except Exception:
                                pass
                self._proc = None


_engine: NativeEngine | None = None
_checked = False


def get_native() -> NativeEngine | None:
    global _engine, _checked
    if not _checked:
        _checked = True
        cmd = _find_command()
        if cmd is not None:
            _engine = NativeEngine(cmd)
    return _engine


def is_available() -> bool:
    return get_native() is not None


def turbo_search(
    board: Board,
    max_depth: int = 8,
    time_limit: float | None = None,
    stop_event=None,
    info=None,
    tt=None,
    strength=None,
    rng=None,
    exact_root: bool = False,
    use_book: bool = False,
    multi_pv: int = 1,
    use_native: bool = True,
) -> SearchResult:
    """Use the native C11 bitboard engine if available, else Python search."""
    if use_book and (strength is None or strength.behavior != "teacher"):
        style = strength.behavior if strength is not None else "normal"
        bm, _ = book.lookup(board, rng=rng, preferred_style=style)
        if bm is not None:
            if info is not None:
                info(SearchInfo(1, 0, bm, 1, 0.0, (bm,)))
            return SearchResult(bm, 0, 1, 1, 0.0, (bm,), ((0, bm),))

    native = get_native() if use_native else None
    if native is not None and not exact_root:
        try:
            return native.search(
                board,
                max_depth=max_depth,
                time_limit=time_limit,
                info=info,
                strength=strength,
                multi_pv=multi_pv,
            )
        except Exception:
            pass
    if native is not None and exact_root:
        try:
            return native.search(
                board,
                max_depth=max_depth,
                time_limit=time_limit,
                info=info,
                strength=strength,
                multi_pv=max(multi_pv, 3),
            )
        except Exception:
            pass

    return py_search(
        board,
        max_depth=min(max_depth, 6),
        time_limit=time_limit,
        stop_event=stop_event,
        info=info,
        tt=tt,
        strength=strength,
        rng=rng,
        exact_root=exact_root,
        use_book=False,
    )
