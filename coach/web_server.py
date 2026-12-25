"""Zero-dependency local HTTP/JSON server + native Edge/Chrome app launcher.

Serves the crisp GPU-rendered vector SVG Lain/Wired UI (coach/web_ui/index.html)
in a standalone frameless Microsoft Edge/Chrome ``--app=`` window while staying
100% pure stdlib and keeping the single-file exe ~12.8 MB.
"""

from __future__ import annotations

import base64
import json
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import book, native, nnue
from engine.board import Board
from engine.core import BLACK, WHITE, square_name
from engine.movegen import generate_legal_moves
from engine.perft import perft
from engine.search import MATE_THRESHOLD, score_to_uci
from engine.strength import BEHAVIORS, ELO_PRESETS, MAX_ELO, MIN_ELO, from_elo
from engine.tt import TranspositionTable
from engine.uci import ENGINE_NAME, ENGINE_VERSION, parse_move

from .discuss import discuss
from .live import BLUNDER_THRESHOLD, MISTAKE_THRESHOLD, LiveCoach
from .overlay.overlay import Arrow, Overlay, select_region
from .review import build_review, explain_mistake, summarize
from .screen_reader.calibrate import calibrate
from .screen_reader.capture import capture_region
from .screen_reader.recognize import recognize
from .screen_reader.templates import load_templates
from .voice import tts

PRESETS = {
    "Start Position": Board.START_FEN,
    "Endgame: KQ vs K": "4k3/8/8/8/8/8/4Q3/4K3 w - - 0 1",
    "Endgame: KR vs K": "4k3/8/8/8/8/8/4R3/4K3 w - - 0 1",
    "Endgame: KP vs K": "8/8/4k3/8/4P3/4K3/8/8 w - - 0 1",
    "Endgame: Lucena Rook": "1K1k4/1P6/8/8/8/8/r7/2R5 w - - 0 1",
    "Tactics: Kiwipete": "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
}

def _app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


DEFAULT_JOURNAL = _app_dir() / "live_journal.jsonl"
DEFAULT_TEMPLATES = _app_dir() / "pieces"
DEFAULT_NNUE = "weights/nnue_tiny.json"


def _asset_path(rel: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        p = Path(sys._MEIPASS) / rel
        if p.exists():
            return p
    return Path(__file__).resolve().parent.parent / rel


def _ui_html_path() -> Path:
    return _asset_path("coach/web_ui/index.html")


def _image_to_bmp_data_uri(image) -> str:
    """Encode screen_reader.Image as a lossless 24-bit BMP data URI (pure stdlib)."""
    import struct
    w, h = image.width, image.height
    row_pad = (4 - (w * 3) % 4) % 4
    row_size = w * 3 + row_pad
    img_size = row_size * h
    header = struct.pack("<2sIHHI", b"BM", 54 + img_size, 0, 0, 54)
    dib = struct.pack("<IIIHHIIIIII", 40, w, h, 1, 24, 0, img_size, 2835, 2835, 0, 0)
    out = bytearray(header + dib)
    src = image.pixels
    stride = w * 3
    for y in range(h - 1, -1, -1):  # bottom-up BMP
        off = y * stride
        row = src[off:off + stride]
        bgr = bytearray(stride)
        bgr[0::3] = row[2::3]
        bgr[1::3] = row[1::3]
        bgr[2::3] = row[0::3]
        out.extend(bgr)
        if row_pad:
            out.extend(b"\x00" * row_pad)
    return "data:image/bmp;base64," + base64.b64encode(out).decode("ascii")


def _compute_captured(board: Board) -> tuple[list[str], list[str], int]:
    """Return (white_captured_black, black_captured_white, mat_diff_cp)."""
    start_counts = {"P": 8, "N": 2, "B": 2, "R": 2, "Q": 1, "p": 8, "n": 2, "b": 2, "r": 2, "q": 1}
    vals = {"P": 1, "N": 3, "B": 3, "R": 5, "Q": 9}
    cur = {k: 0 for k in start_counts}
    for sq in board.squares:
        if sq in cur:
            cur[sq] += 1
    w_cap, b_cap = [], []
    for k in ("Q", "R", "B", "N", "P"):
        w_cap.extend([k.lower()] * max(0, start_counts[k.lower()] - cur[k.lower()]))
        b_cap.extend([k] * max(0, start_counts[k] - cur[k]))
    w_mat = sum(cur[k] * vals[k] for k in vals)
    b_mat = sum(cur[k.lower()] * vals[k] for k in vals)
    return w_cap, b_cap, w_mat - b_mat


def _build_pgn(moves: list[str], start_fen: str, result: str = "*") -> str:
    headers = [
        '[Event "EliLainChessEng // Layer 07"]',
        '[Site "Local"]',
        f'[Result "{result}"]',
    ]
    if start_fen != Board.START_FEN:
        headers.append('[SetUp "1"]')
        headers.append(f'[FEN "{start_fen}"]')
    body = []
    for i, uci in enumerate(moves):
        if i % 2 == 0:
            body.append(f"{i // 2 + 1}.")
        body.append(uci)
    body.append(result)
    return "\n".join(headers) + "\n\n" + " ".join(body) + "\n"


def _find_browser() -> str | None:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    return shutil.which("msedge") or shutil.which("chrome") or shutil.which("chromium")


class CoachState:
    def __init__(self):
        self.lock = threading.Lock()
        self.board = Board()
        self.start_fen = Board.START_FEN
        self.tt = TranspositionTable()
        self.rng = random.Random()
        self.history: list[str] = []
        self.last_move: dict | None = None
        self.arrows: list[dict] = []
        self.mode = "white"      # white | black | analysis
        self.behavior = "teacher"
        self.elo = 1200
        self.limit = True
        self.depth = 7 if native.is_available() else 4
        self.use_book = True
        self.use_turbo = native.is_available()
        self.use_nnue = False
        self.use_voice = False
        self.auto_hint = True
        self.eval_cp = 0         # white POV
        self.eval_text = "+0.0"
        self.pv = ""
        self.top3: list[dict] = []
        self.feedback = "Connected to EliLainChessEng v0.3 // Teacher mode active. Make a move — every swing is scored and explained."
        self.feedback_kind = "info"
        self.game_over = ""
        self.pending_best = (None, 0)
        self.vision_region: tuple[int, int, int, int] | None = None
        self.vision_board: Board | None = None
        self.vision_templates = str(DEFAULT_TEMPLATES)
        self.vision_castling = "KQkq"
        self.vision_flipped = False
        self.vision_player_color = "w"   # "w" | "b" — watches ONLY YOU!
        self.vision_show_hints = True
        self.vision_voice = False
        self.vision_coach: LiveCoach | None = None
        self.vision_feed: list[dict] = []
        self.vision_arrows: list[dict] = []
        self.journal_path = DEFAULT_JOURNAL if DEFAULT_JOURNAL.parent.exists() else Path("live_journal.jsonl")
        self._last_frame = None
        self._vision_overlay: Overlay | None = None

    def _use_native(self) -> bool:
        return self.use_turbo and not self.use_nnue and native.is_available()

    def _strength(self):
        if not self.limit and self.behavior in ("normal", "punisher"):
            return None
        return from_elo(self.elo, self.behavior)

    def _engine_turn(self) -> bool:
        if self.mode == "analysis":
            return False
        return (self.mode == "white" and self.board.side_to_move == BLACK) or \
               (self.mode == "black" and self.board.side_to_move == WHITE)

    def _journal(self, entry: dict):
        try:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.journal_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            pass

    def _journal_count(self) -> int:
        try:
            if self.journal_path.exists():
                return sum(1 for ln in self.journal_path.read_text(encoding="utf-8").splitlines() if ln.strip())
        except OSError:
            pass
        return 0

    def _analyze_current(self, depth=None):
        legal = generate_legal_moves(self.board)
        if not legal:
            if self.board.in_check(self.board.side_to_move):
                w = "Black" if self.board.side_to_move == WHITE else "White"
                self.game_over = f"Checkmate — {w} wins."
            else:
                self.game_over = "Stalemate — draw."
            return
        self.game_over = ""
        d = depth or (min(6, self.depth) if self._use_native() else min(4, self.depth))
        res = native.turbo_search(
            Board(self.board.to_fen()), max_depth=d, tt=self.tt,
            exact_root=True, multi_pv=3, use_native=self._use_native(),
        )
        self.pending_best = (res.best_move, res.score)
        white_sc = res.score if self.board.side_to_move == WHITE else -res.score
        self.eval_cp = white_sc
        if abs(white_sc) >= MATE_THRESHOLD:
            self.eval_text = score_to_uci(white_sc).replace("mate ", "M")
        else:
            self.eval_text = f"{white_sc / 100:+.1f}"
        self.pv = " ".join(str(m) for m in res.pv) if res.pv else (str(res.best_move) if res.best_move else "")
        self.top3 = [
            {"move": str(mv), "score": score_to_uci(sc)}
            for sc, mv in res.root_scores[:3]
        ]

    def snapshot(self) -> dict:
        legal_map: dict[str, list[str]] = {}
        for m in generate_legal_moves(self.board):
            fs = square_name(m.from_sq)
            ts = square_name(m.to_sq)
            promo = m.promo.lower() if m.promo else ""
            legal_map.setdefault(fs, []).append(ts + promo)
        ns = nnue.status()
        nat = native.get_native()
        in_chk_sq = ""
        if self.board.in_check(self.board.side_to_move):
            in_chk_sq = square_name(self.board.king_sq[self.board.side_to_move])
        w_cap, b_cap, mat_diff = _compute_captured(self.board)
        tpl_count = 0
        try:
            tp = Path(self.vision_templates)
            if tp.exists():
                tpl_count = sum(1 for f in tp.rglob("*.png"))
        except OSError:
            pass
        return {
            "engine": ENGINE_NAME,
            "version": ENGINE_VERSION,
            "fen": self.board.to_fen(),
            "side": "w" if self.board.side_to_move == WHITE else "b",
            "inCheckSq": in_chk_sq,
            "legalMoves": legal_map,
            "history": list(self.history),
            "lastMove": self.last_move,
            "arrows": list(self.arrows),
            "capturedByWhite": w_cap,
            "capturedByBlack": b_cap,
            "materialDiff": mat_diff,
            "opening": book.opening_name(self.board) or "",
            "evalCp": self.eval_cp,
            "evalText": self.eval_text,
            "pv": self.pv,
            "top3": self.top3,
            "feedback": self.feedback,
            "feedbackKind": self.feedback_kind,
            "gameOver": self.game_over,
            "config": {
                "mode": self.mode,
                "behavior": self.behavior,
                "elo": self.elo,
                "limit": self.limit,
                "depth": self.depth,
                "book": self.use_book,
                "turbo": self.use_turbo,
                "nnue": self.use_nnue,
                "voice": self.use_voice,
                "autoHint": self.auto_hint,
            },
            "meta": {
                "presets": PRESETS,
                "behaviors": list(BEHAVIORS),
                "eloPresets": [{"label": lbl, "elo": e} for lbl, e in ELO_PRESETS],
                "nativeAvailable": nat is not None,
                "nativeActive": self._use_native(),
                "nativeCmd": " ".join(nat.cmd) if nat else "",
                "nnueLoaded": ns["loaded"],
                "nnueBackend": ns["backend"] or "none",
                "voiceBackend": tts.choose_backend() or "fallback",
                "journalPath": str(self.journal_path),
                "journalCount": self._journal_count(),
                "templatesCount": tpl_count,
                "visionRegion": list(self.vision_region) if self.vision_region else None,
                "visionTemplates": self.vision_templates,
                "visionCastling": self.vision_castling,
                "visionFlipped": self.vision_flipped,
                "visionFen": self.vision_board.to_fen() if self.vision_board else "",
                "overlayActive": self._vision_overlay is not None,
            },
        }

    def apply_config(self, cfg: dict):
        if "mode" in cfg and cfg["mode"] in ("white", "black", "analysis"):
            self.mode = cfg["mode"]
        if "behavior" in cfg and cfg["behavior"] in BEHAVIORS:
            self.behavior = cfg["behavior"]
            if self.behavior == "punisher":
                self.limit = False
            elif "limit" not in cfg:
                self.limit = True
        if "elo" in cfg:
            self.elo = max(MIN_ELO, min(MAX_ELO, int(cfg["elo"])))
        if "limit" in cfg:
            self.limit = bool(cfg["limit"])
        if "depth" in cfg:
            self.depth = max(1, min(12, int(cfg["depth"])))
        if "book" in cfg:
            self.use_book = bool(cfg["book"])
        if "turbo" in cfg:
            self.use_turbo = bool(cfg["turbo"])
        if "voice" in cfg:
            self.use_voice = bool(cfg["voice"])
        if "autoHint" in cfg:
            self.auto_hint = bool(cfg["autoHint"])
        if "nnue" in cfg:
            want = bool(cfg["nnue"])
            if want and not self.use_nnue:
                nnue.load(DEFAULT_NNUE, backend="auto")
            elif not want and self.use_nnue:
                nnue.clear()
            self.use_nnue = want

    def new_game(self, fen: str | None = None):
        target = fen or Board.START_FEN
        self.board = Board(target)
        self.start_fen = target
        self.tt.clear()
        self.history.clear()
        self.last_move = None
        self.arrows = []
        self.game_over = ""
        self.feedback = f"Session initialized ({self.behavior.upper()} · {self.elo if self.limit else 'MAX'})."
        self.feedback_kind = "info"
        if self._engine_turn():
            self._play_engine_move()
        else:
            self._analyze_current()

    def _play_engine_move(self) -> str:
        if not generate_legal_moves(self.board):
            return ""
        strength = self._strength()
        eng_before = Board(self.board.to_fen())
        res = native.turbo_search(
            Board(self.board.to_fen()), max_depth=self.depth, tt=self.tt,
            strength=strength, rng=self.rng, exact_root=True,
            use_book=self.use_book, multi_pv=3, use_native=self._use_native(),
        )
        if res.best_move is None:
            return ""
        mv = res.best_move
        self.board.make_move(mv)
        self.history.append(str(mv))
        self.last_move = {"from": square_name(mv.from_sq), "to": square_name(mv.to_sq)}
        top_pair = res.root_scores[0] if res.root_scores else (res.score, mv)
        if strength is not None and str(mv) != str(top_pair[1]):
            eng_loss = max(0, top_pair[0] - res.score)
            msg = explain_mistake(eng_before, mv, top_pair[1], eng_loss)
            note = f"Engine ({strength.behavior.upper()}, {strength.elo}) slipped on purpose: {msg}"
            if self.use_voice and strength.behavior == "teacher":
                tts.speak(f"I played {mv}. Can you spot my mistake?", async_mode=True)
            return note
        tag = f"{strength.behavior.upper()}, {strength.elo}" if strength else "MAX"
        return f"Engine ({tag}) played {mv} ({score_to_uci(res.score)}) · {res.nodes:,} nodes · {res.time * 1000:.0f} ms"

    def play_move(self, uci: str):
        mv = parse_move(self.board, uci.lower())
        if mv is None:
            raise ValueError(f"Illegal move: {uci}")
        prev_board = Board(self.board.to_fen())
        prev_fen = prev_board.to_fen()
        prev_best, prev_score = self.pending_best

        self.board.make_move(mv)
        self.history.append(str(mv))
        self.last_move = {"from": square_name(mv.from_sq), "to": square_name(mv.to_sq)}
        self.arrows = []

        notes = []
        kind = "good"
        if generate_legal_moves(self.board):
            coach_res = native.turbo_search(
                Board(self.board.to_fen()),
                max_depth=min(6, self.depth) if self._use_native() else min(4, self.depth),
                tt=self.tt, exact_root=True, multi_pv=3, use_native=self._use_native(),
            )
            if prev_best is not None and abs(prev_score) < MATE_THRESHOLD and abs(coach_res.score) < MATE_THRESHOLD:
                loss = max(0, prev_score + coach_res.score)
                if str(mv) == str(prev_best):
                    notes.append(f"Optimal! {mv} matched the engine's top move.")
                    kind = "good"
                elif loss >= MISTAKE_THRESHOLD:
                    expl = explain_mistake(prev_board, mv, prev_best, loss)
                    kind = "bad" if loss >= BLUNDER_THRESHOLD else "warn"
                    notes.append(("Blunder — " if kind == "bad" else "Inaccuracy — ") + expl)
                    if self.auto_hint:
                        self.arrows = [
                            {"from": square_name(mv.from_sq), "to": square_name(mv.to_sq), "color": "#f87171"},
                            {"from": square_name(prev_best.from_sq), "to": square_name(prev_best.to_sq), "color": "#4fd1c5"},
                        ]
                    self._journal({"fen": prev_fen, "played": str(mv), "best": str(prev_best), "loss": loss})
                    if self.use_voice:
                        tts.speak(expl, async_mode=True)
                else:
                    notes.append(f"Played {mv} (Δ {loss / 100:.1f} pawns). Best was {prev_best}.")
                    kind = "info"

        if self._engine_turn() and generate_legal_moves(self.board):
            eng_note = self._play_engine_move()
            if eng_note:
                notes.append(eng_note)

        self._analyze_current()
        self.feedback = "  ".join(notes) or f"Played {mv}."
        self.feedback_kind = kind

    def hint(self):
        self._analyze_current(depth=min(8, self.depth) if self._use_native() else min(4, self.depth))
        best = self.pending_best[0]
        if best is not None:
            self.arrows = [{"from": square_name(best.from_sq), "to": square_name(best.to_sq), "color": "#4fd1c5"}]
            self.feedback = f"Hint: {best} ({self.eval_text})  ·  PV: {self.pv}"
            self.feedback_kind = "cyan"
            if self.use_voice:
                tts.speak(f"Try {best}", async_mode=True)

    def undo(self):
        steps = 2 if (self.mode != "analysis" and len(self.history) >= 2) else 1
        for _ in range(min(steps, len(self.history))):
            self.board.unmake_move()
            self.history.pop()
        self.last_move = None
        self.arrows = []
        self.feedback = "Move undone."
        self.feedback_kind = "info"
        self._analyze_current()


def _make_handler(state: CoachState, html_bytes: bytes, stop_event: threading.Event):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _send_json(self, obj: dict, code: int = 200):
            data = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html_bytes)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(html_bytes)
            elif path in ("/bg.jpg", "/icon.png", "/favicon.ico"):
                mapping = {
                    "/bg.jpg": ("coach/web_ui/bg.jpg", "image/jpeg"),
                    "/icon.png": ("coach/web_ui/icon.png", "image/png"),
                    "/favicon.ico": ("assets/elilain.ico", "image/x-icon"),
                }
                rel, ctype = mapping[path]
                ap = _asset_path(rel)
                if ap.exists():
                    blob = ap.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(blob)))
                    self.send_header("Cache-Control", "max-age=3600")
                    self.end_headers()
                    self.wfile.write(blob)
                else:
                    self._send_json({"error": "asset not found"}, 404)
            elif path == "/api/state":
                with state.lock:
                    snap = state.snapshot()
                self._send_json(snap)
            elif path == "/api/pgn":
                with state.lock:
                    pgn = _build_pgn(state.history, state.start_fen)
                data = pgn.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/x-chess-pgn; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="elilain_game.pgn"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            elif path == "/api/drills":
                entries = []
                if state.journal_path.exists():
                    for line in state.journal_path.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if line:
                            try:
                                entries.append(json.loads(line))
                            except json.JSONDecodeError:
                                pass
                plan = build_review(entries)
                summary = summarize(plan)
                drills_out = []
                for e in plan:
                    legal_map: dict[str, list[str]] = {}
                    try:
                        db = Board(e.fen)
                        for m in generate_legal_moves(db):
                            legal_map.setdefault(square_name(m.from_sq), []).append(
                                square_name(m.to_sq) + (m.promo.lower() if m.promo else "")
                            )
                    except ValueError:
                        pass
                    drills_out.append({
                        "fen": e.fen,
                        "played": e.played,
                        "best": e.best,
                        "loss": e.loss,
                        "quality": e.quality,
                        "theme": e.theme,
                        "lesson": e.lesson,
                        "legalMoves": legal_map,
                    })
                self._send_json({"summary": summary, "drills": drills_out})
            else:
                self._send_json({"error": "not found"}, 404)

        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            try:
                body = self._read_json()
                if path == "/api/new":
                    with state.lock:
                        state.apply_config(body)
                        state.new_game(body.get("fen"))
                        snap = state.snapshot()
                    self._send_json(snap)
                elif path == "/api/config":
                    with state.lock:
                        state.apply_config(body)
                        snap = state.snapshot()
                    self._send_json(snap)
                elif path == "/api/move":
                    with state.lock:
                        state.play_move(body.get("move", ""))
                        snap = state.snapshot()
                    self._send_json(snap)
                elif path == "/api/hint":
                    with state.lock:
                        state.hint()
                        snap = state.snapshot()
                    self._send_json(snap)
                elif path == "/api/undo":
                    with state.lock:
                        state.undo()
                        snap = state.snapshot()
                    self._send_json(snap)
                elif path == "/api/discuss":
                    q = body.get("question", "").strip()
                    src = body.get("source", "play")
                    with state.lock:
                        b = Board(state.vision_board.to_fen()) if (src == "vision" and state.vision_board) else Board(state.board.to_fen())
                        last_fb = state.feedback
                        d = state.depth
                    reply, facts, mode = discuss(
                        b, q, depth=d, tt=state.tt, last_feedback=last_fb,
                        llm_url=body.get("llmUrl", ""),
                        api_key=body.get("apiKey", ""),
                        model=body.get("model", "auto"),
                    )
                    if body.get("speak"):
                        tts.speak(reply, async_mode=True)
                    self._send_json({"reply": reply, "mode": mode, "facts": facts})
                elif path == "/api/vision/pick":
                    region = select_region()
                    img_uri = ""
                    if region:
                        with state.lock:
                            state.vision_region = tuple(region)
                        try:
                            frame = capture_region(*region)
                            with state.lock:
                                state._last_frame = frame
                            img_uri = _image_to_bmp_data_uri(frame)
                        except Exception:
                            pass
                    self._send_json({"region": list(region) if region else None, "image": img_uri})
                elif path == "/api/vision/reset":
                    with state.lock:
                        state.vision_coach = None
                        state.vision_board = None
                        state.vision_feed.clear()
                        state.vision_arrows.clear()
                        if state._vision_overlay is not None:
                            state._vision_overlay.close()
                            state._vision_overlay = None
                    self._send_json({"ok": True})
                elif path == "/api/vision/snap":
                    with state.lock:
                        reg = body.get("region") or (list(state.vision_region) if state.vision_region else None)
                        tpl_dir = body.get("templates") or state.vision_templates
                        castling = body.get("castling") or state.vision_castling
                        player_color = (body.get("playerColor") or state.vision_player_color).lower()
                        if player_color not in ("w", "b"):
                            player_color = "w"
                        flipped = bool(body.get("flipped", player_color == "b"))
                        show_hints = bool(body.get("showHints", state.vision_show_hints))
                        use_voice = bool(body.get("voice", state.vision_voice))
                        use_overlay = bool(body.get("overlay", False))
                        reset_req = bool(body.get("reset", False))

                        state.vision_templates = tpl_dir
                        state.vision_castling = castling
                        state.vision_player_color = player_color
                        state.vision_flipped = flipped
                        state.vision_show_hints = show_hints
                        state.vision_voice = use_voice
                        if reset_req:
                            state.vision_coach = None
                            state.vision_feed.clear()
                            state.vision_arrows.clear()

                    if not reg or len(reg) != 4:
                        self._send_json({"error": "No board region selected yet. Click PICK REGION first."}, 400)
                        return
                    x, y, w, h = (int(v) for v in reg)
                    frame = capture_region(x, y, w, h)
                    data_uri = _image_to_bmp_data_uri(frame)
                    out = {
                        "image": data_uri, "region": [x, y, w, h],
                        "fen": state.vision_board.to_fen() if state.vision_board else "",
                        "changed": False, "best": "", "score": "",
                        "theme": "", "conf": None, "error": "",
                        "kind": "unchanged", "tip": "",
                        "arrows": list(state.vision_arrows),
                        "feed": list(state.vision_feed[-30:]),
                        "playerColor": player_color,
                    }
                    with state.lock:
                        state._last_frame = frame
                    try:
                        with state.lock:
                            vc = state.vision_coach
                            need_new = (
                                vc is None
                                or vc.flipped != flipped
                                or vc.castling != castling
                                or vc.player_color != (WHITE if player_color == "w" else BLACK)
                            )
                            if need_new:
                                templates = load_templates(tpl_dir)
                                vc = LiveCoach(
                                    templates, flipped=flipped, castling=castling,
                                    depth=2, player_color=player_color,
                                    show_hints=show_hints, use_native=state._use_native(),
                                )
                                state.vision_coach = vc
                            else:
                                vc.show_hints = show_hints
                        prev_journal_len = len(vc.journal)
                        res = vc.on_image(frame)
                        if res is not None:
                            arrows = []
                            if res.previous_best is not None and res.kind in ("inaccuracy", "blunder"):
                                if res.played is not None:
                                    arrows.append({"from": square_name(res.played.from_sq), "to": square_name(res.played.to_sq), "color": "#cc5446"})
                                arrows.append({"from": square_name(res.previous_best.from_sq), "to": square_name(res.previous_best.to_sq), "color": "#5cc2d6"})
                            elif res.best is not None and res.is_player_turn and show_hints:
                                arrows.append({"from": square_name(res.best.from_sq), "to": square_name(res.best.to_sq), "color": "#5cc2d6"})

                            # Persist only newly recorded PLAYER mistakes to live_journal.jsonl
                            if len(vc.journal) > prev_journal_len:
                                for new_entry in vc.journal[prev_journal_len:]:
                                    state._journal(new_entry)

                            if use_voice and res.kind in ("good", "inaccuracy", "blunder", "hint", "opponent"):
                                tts.speak(res.tip, async_mode=True)

                            # Drive real Windows click-through arrow overlay if enabled
                            with state.lock:
                                if use_overlay:
                                    ov = state._vision_overlay
                                    bbox = (x, y, x + w, y + h)
                                    if ov is None or ov.board_bbox != bbox or ov.flipped != flipped:
                                        if ov is not None:
                                            ov.close()
                                        ov = Overlay(bbox, flipped=flipped)
                                        state._vision_overlay = ov
                                        threading.Thread(target=ov.run, daemon=True).start()
                                    ov_arrows = []
                                    if res.previous_best is not None and res.kind in ("inaccuracy", "blunder"):
                                        ov_arrows.append(Arrow(res.previous_best.from_sq, res.previous_best.to_sq, color="#5cc2d6"))
                                    elif res.best is not None and res.is_player_turn and show_hints:
                                        ov_arrows.append(Arrow(res.best.from_sq, res.best.to_sq, color="#5cc2d6"))
                                    ov.set_arrows(ov_arrows)
                                elif state._vision_overlay is not None:
                                    state._vision_overlay.close()
                                    state._vision_overlay = None

                            entry = {
                                "kind": res.kind,
                                "played": str(res.played) if res.played else "",
                                "best": str(res.best) if res.best else "",
                                "loss": res.loss,
                                "tip": res.tip,
                                "isPlayer": res.is_player_move,
                            }
                            with state.lock:
                                state.vision_board = Board(res.fen)
                                state.vision_arrows = arrows
                                state.vision_feed.append(entry)
                            out.update({
                                "changed": True,
                                "fen": res.fen,
                                "best": str(res.best) if res.best else "",
                                "score": score_to_uci(res.score),
                                "theme": res.theme,
                                "conf": res.confidence,
                                "kind": res.kind,
                                "tip": res.tip,
                                "arrows": arrows,
                                "feed": list(state.vision_feed[-30:]),
                            })
                        else:
                            out["tip"] = "Watching your board — no new move yet."
                    except FileNotFoundError:
                        out["error"] = "No piece templates yet! Put your board on the Start Position and click '1-CLICK CALIBRATE'."
                    except Exception as err:
                        out["error"] = f"Calibrate a theme for this board first: {err}"
                    self._send_json(out)
                elif path == "/api/vision/calibrate":
                    with state.lock:
                        frame = state._last_frame
                        reg = state.vision_region
                        tpl_dir = body.get("templates") or state.vision_templates
                        flipped = bool(body.get("flipped", state.vision_flipped))
                    if frame is None and reg is not None:
                        frame = capture_region(*reg)
                    if frame is None:
                        self._send_json({"error": "Snap a board region first."}, 400)
                        return
                    fen = (body.get("fen") or Board.START_FEN).strip()
                    theme = (body.get("theme") or "default").strip()
                    bbox = (0, 0, frame.width, frame.height)
                    saved = calibrate(frame, fen, tpl_dir, theme=theme,
                                      bbox=bbox, flipped=flipped, overwrite=True)
                    with state.lock:
                        state.vision_coach = None
                    self._send_json({"saved": sum(saved.values()), "path": f"{tpl_dir}/{theme}"})
                elif path == "/api/drills/clear":
                    try:
                        if state.journal_path.exists():
                            state.journal_path.write_text("", encoding="utf-8")
                    except OSError as err:
                        self._send_json({"error": str(err)}, 500)
                        return
                    self._send_json({"ok": True})
                elif path == "/api/voice/test":
                    backend = tts.choose_backend()
                    tts.speak("Copland O S online. Layer 7 connected.", async_mode=True)
                    self._send_json({"ok": True, "backend": backend or "fallback"})
                elif path == "/api/llm/ping":
                    url = (body.get("llmUrl") or "").strip()
                    if not url:
                        self._send_json({"ok": False, "status": "No URL configured (offline engine coach active)"})
                        return
                    base = url.split("/chat/completions")[0].rstrip("/") + "/models"
                    headers = {}
                    if body.get("apiKey"):
                        headers["Authorization"] = f"Bearer {body['apiKey'].strip()}"
                    try:
                        req = urllib.request.Request(base, headers=headers)
                        with urllib.request.urlopen(req, timeout=3.0) as resp:
                            self._send_json({"ok": True, "status": f"ONLINE ({resp.status})"})
                    except urllib.error.HTTPError as he:
                        self._send_json({"ok": False, "status": f"HTTP {he.code} (check API key)"})
                    except Exception as ex:
                        self._send_json({"ok": False, "status": f"Offline ({ex})"})
                elif path == "/api/selftest":
                    nat = native.get_native()
                    if nat is not None:
                        nodes, ms, nps = nat.perft(Board(), 5)
                        res = nat.search(Board(), max_depth=8)
                        self._send_json({
                            "mode": "NATIVE C11 BITBOARDS",
                            "perftDepth": 5,
                            "perftNodes": nodes,
                            "perftMs": round(ms, 1),
                            "perftNps": int(nps),
                            "searchDepth": 8,
                            "bestMove": str(res.best_move),
                            "score": score_to_uci(res.score),
                            "searchNodes": res.nodes,
                            "searchMs": round(res.time * 1000, 1),
                            "pv": " ".join(str(m) for m in res.pv),
                            "pass": nodes == 4865609 and res.best_move is not None,
                        })
                    else:
                        t0 = time.perf_counter()
                        nodes = perft(Board(), 3)
                        dt = (time.perf_counter() - t0) * 1000
                        res = native.turbo_search(Board(), max_depth=4, use_native=False)
                        self._send_json({
                            "mode": "PYTHON 0x88",
                            "perftDepth": 3,
                            "perftNodes": nodes,
                            "perftMs": round(dt, 1),
                            "perftNps": int(nodes / (dt / 1000)) if dt > 0 else 0,
                            "searchDepth": 4,
                            "bestMove": str(res.best_move),
                            "score": score_to_uci(res.score),
                            "searchNodes": res.nodes,
                            "searchMs": round(res.time * 1000, 1),
                            "pv": " ".join(str(m) for m in res.pv),
                            "pass": nodes == 8902 and res.best_move is not None,
                        })
                elif path == "/api/shutdown":
                    self._send_json({"ok": True})
                    stop_event.set()
                else:
                    self._send_json({"error": "not found"}, 404)
            except Exception as err:
                self._send_json({"error": str(err)}, 400)

    return Handler


def start_server():
    html_bytes = _ui_html_path().read_bytes()
    state = CoachState()
    stop_event = threading.Event()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(state, html_bytes, stop_event))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/", stop_event, state


def run_web_ui():
    browser = _find_browser()
    if browser is None:
        from .gui import run_gui
        run_gui()
        return

    server, url, stop_event, state = start_server()
    profile_dir = tempfile.mkdtemp(prefix="elilain_ui_")
    proc = subprocess.Popen(
        [
            browser,
            f"--app={url}",
            "--window-size=1320,820",
            "--disable-extensions",
            "--no-first-run",
            "--no-default-browser-check",
            f"--user-data-dir={profile_dir}",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        while proc.poll() is None and not stop_event.is_set():
            time.sleep(0.25)
    finally:
        if state._vision_overlay is not None:
            state._vision_overlay.close()
            state._vision_overlay = None
        nat = native.get_native()
        if nat is not None:
            nat.close()
        server.shutdown()
        server.server_close()
        shutil.rmtree(profile_dir, ignore_errors=True)
