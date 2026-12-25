"""EliLainChessEng — Serial Experiments Lain ("THE WIRED" / NAVI) Desktop UI.

Built with pure tkinter (zero external dependencies) following UI/UX Pro Max
principles:
- Double-bezel ("hardware tray") nested containers for physical depth
- High-contrast OLED obsidian + Lain Wired palette (WCAG AA+ >= 5.1:1 text)
- Custom segmented navigation bar with active cyan underline & Ctrl+1..5
- Margin-framed board canvas with hover ring, check halo, dual-casing arrows,
  and click-to-move interaction
- Flat custom buttons with hover/active states, keyboard shortcuts, and live
  telemetry status pills (Turbo, Behavior, Elo, Eval)
- All 5 integrated workspaces: Play & Coach, Discuss / Navi Chat,
  Vision / Screen Share, Review & Drill, Engine / UCI
"""

from __future__ import annotations

import json
import random
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk

from engine import book, native, nnue
from engine.board import Board
from engine.core import (
    BLACK, WHITE, Move, file_of, make_square, piece_color, rank_of,
)
from engine.movegen import generate_legal_moves
from engine.perft import perft
from engine.search import MATE_THRESHOLD, score_to_uci
from engine.strength import BEHAVIORS, ELO_PRESETS, MAX_ELO, MIN_ELO, from_elo
from engine.tt import TranspositionTable
from engine.uci import ENGINE_NAME, ENGINE_VERSION

from .discuss import discuss
from .live import BLUNDER_THRESHOLD, MISTAKE_THRESHOLD, LiveCoach
from .overlay.overlay import Arrow, Overlay, select_region
from .review import build_review, explain_mistake, parse_friendly_move, summarize
from .screen_reader.calibrate import calibrate
from .screen_reader.capture import capture_region
from .screen_reader.image import load_png
from .screen_reader.recognize import recognize
from .screen_reader.templates import load_templates
from .voice import tts

# ---------------------------------------------------------------------------
# THE WIRED / LAIN DESIGN TOKENS (UI/UX Pro Max OLED Dark Mode)
# ---------------------------------------------------------------------------
BG = "#09090f"          # Wired Void (OLED obsidian base)
SURFACE_1 = "#10101a"   # Navi outer shell / chrome
SURFACE_2 = "#161624"   # Card inner core
SURFACE_3 = "#1d1d30"   # Recessed inputs / hover wells
BORDER_HAIR = "#2b2b46" # Crisp 1px Wired grid hairline
BORDER_GLOW = "#4a4a78" # Focused / active bevel

FG = "#eef0f8"          # Primary crisp cool white (16.5:1)
FG_SUB = "#a9b0c8"      # Secondary labels (8.2:1)
FG_MUTED = "#7e86a3"    # Eyebrows & coordinates (5.1:1)

LAIN_CYAN = "#4fd1c5"       # Primary Wired signal / active nav / best move
LAIN_CYAN_DIM = "#1b3b3a"   # Subtle cyan pill fill
LAIN_ROSE = "#e892b2"       # Signature Lain/Sakura focal CTA / selection
LAIN_ROSE_DIM = "#3b1f2d"   # Subtle rose pill fill
LAIN_ROSE_HOV = "#f2aec7"   # Rose hover
LAIN_VIOLET = "#9f7aea"     # Secondary Wired accent
LAIN_VIOLET_DIM = "#261f3d" # Subtle violet pill fill

GOOD = "#4ade80"        # Phosphor green (optimal / online / pass)
WARN = "#fbbf24"        # Amber (inaccuracy / teacher slip)
BAD = "#f87171"         # Crimson coral (blunder / check halo)

# Board squares: cool porcelain-slate & deep twilight indigo (zero harsh glare)
SQ_LIGHT = "#d6dae6"
SQ_DARK = "#393c58"
SQ_LAST_LIGHT = "#8877aa"
SQ_LAST_DARK = "#594b7a"
SQ_SEL = "#e892b2"
SQ_HOVER_LIGHT = "#c2e6e2"
SQ_HOVER_DARK = "#2d5558"

GLYPHS = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟",
}

BEHAVIOR_SHORT = {
    "normal": "Normal",
    "teacher": "Teacher",
    "aggressive": "Sharp",
    "solid": "Solid",
    "punisher": "Punish",
}

BEHAVIOR_DESC = {
    "normal": "Balanced play calibrated to your chosen Elo.",
    "teacher": "Intentionally creates learnable mistakes & explains them.",
    "aggressive": "Favors tactical sharpness, forcing moves & captures.",
    "solid": "Low-risk positional play with fewer blunders.",
    "punisher": "Full accuracy — zero mercy, punishes every slip.",
}

PRESETS = {
    "Start Position": Board.START_FEN,
    "Endgame: KQ vs K": "4k3/8/8/8/8/8/4Q3/4K3 w - - 0 1",
    "Endgame: KR vs K": "4k3/8/8/8/8/8/4R3/4K3 w - - 0 1",
    "Endgame: KP vs K": "8/8/4k3/8/4P3/4K3/8/8 w - - 0 1",
    "Endgame: Lucena Rook": "1K1k4/1P6/8/8/8/8/r7/2R5 w - - 0 1",
    "Tactics: Kiwipete": "r3k2r/p1ppqpb1/bn2pnp1/3PN3/1p2P3/2N2Q1p/PPPBBPPP/R3K2R w KQkq - 0 1",
}

DEFAULT_JOURNAL = "live_journal.jsonl"
DEFAULT_TEMPLATES = "pieces"
DEFAULT_NNUE = "weights/nnue_tiny.json"


# ---------------------------------------------------------------------------
# FONT PICKER (selects sharpest installed Windows fonts automatically)
# ---------------------------------------------------------------------------
def _pick_font(root: tk.Tk, candidates: tuple[str, ...], fallback: str) -> str:
    try:
        fams = set(tkfont.families(root))
        for name in candidates:
            if name in fams:
                return name
    except Exception:
        pass
    return fallback


# ---------------------------------------------------------------------------
# PURE-STDLIB BOARD & IMAGE HELPERS
# ---------------------------------------------------------------------------
def _square_at(x, y, board_size, flipped, margin=0):
    ix = x - margin
    iy = y - margin
    inner = board_size - 2 * margin
    if ix < 0 or iy < 0 or ix >= inner or iy >= inner:
        return None
    cell = inner / 8
    col = int(ix // cell)
    row = int(iy // cell)
    if not (0 <= col < 8 and 0 <= row < 8):
        return None
    f = 7 - col if flipped else col
    r = row if flipped else 7 - row
    return make_square(f, r)


def _image_to_ppm_photo(image, max_size=260):
    """Convert screen_reader.Image to tk.PhotoImage via raw PPM (zero PIL/numpy)."""
    w, h = image.width, image.height
    scale = max(1, max(w, h) // max_size)
    nw = max(1, w // scale)
    nh = max(1, h // scale)
    out = bytearray()
    src = image.pixels
    stride = w * 3
    for y in range(nh):
        sy = min(h - 1, y * scale)
        row_off = sy * stride
        for x in range(nw):
            sx = min(w - 1, x * scale)
            off = row_off + sx * 3
            out.extend(src[off:off + 3])
    return tk.PhotoImage(data=f"P6\n{nw} {nh}\n255\n".encode("ascii") + bytes(out))


def _draw_board(canvas, board, size, flipped=False, selected=None,
                legal_targets=(), last_move=None, arrows=(),
                hover_sq=None, margin=20, font_mono="Consolas"):
    canvas.delete("all")
    inner = size - 2 * margin
    cell = inner / 8
    target_set = set(legal_targets)

    # Outer Navi bezel margin
    canvas.create_rectangle(0, 0, size, size, fill=SURFACE_1, outline="")
    canvas.create_rectangle(margin - 1, margin - 1, size - margin + 1, size - margin + 1,
                            fill=BG, outline=BORDER_GLOW, width=1)

    in_chk = board.in_check(board.side_to_move)
    chk_sq = board.king_sq[board.side_to_move] if in_chk else -1

    for r in range(8):
        for f in range(8):
            sq = make_square(f, r)
            col = 7 - f if flipped else f
            row = r if flipped else 7 - r
            x0 = margin + col * cell
            y0 = margin + row * cell
            x1 = x0 + cell
            y1 = y0 + cell
            is_light = (f + r) % 2 == 1

            if sq == selected:
                fill = SQ_SEL
            elif last_move is not None and sq in (last_move.from_sq, last_move.to_sq):
                fill = SQ_LAST_LIGHT if is_light else SQ_LAST_DARK
            elif sq == hover_sq:
                fill = SQ_HOVER_LIGHT if is_light else SQ_HOVER_DARK
            else:
                fill = SQ_LIGHT if is_light else SQ_DARK

            canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")

            # King check halo
            if sq == chk_sq:
                canvas.create_rectangle(
                    x0 + 2, y0 + 2, x1 - 2, y1 - 2,
                    outline=BAD, width=max(2, int(cell * 0.08)),
                )

            # Legal target indicator
            if sq in target_set:
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if board.squares[sq] is not None:
                    canvas.create_oval(
                        x0 + 4, y0 + 4, x1 - 4, y1 - 4,
                        outline=LAIN_CYAN, width=max(3, int(cell * 0.07)),
                    )
                else:
                    rad = cell * 0.145
                    canvas.create_oval(
                        cx - rad - 1, cy - rad - 1, cx + rad + 1, cy + rad + 1,
                        fill="#0e1520", outline="",
                    )
                    canvas.create_oval(
                        cx - rad, cy - rad, cx + rad, cy + rad,
                        fill=LAIN_CYAN, outline="",
                    )

            # Crisp Unicode piece with subtle depth shadow
            piece = board.squares[sq]
            if piece is not None:
                font_size = max(12, int(cell * 0.62))
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if piece.isupper():
                    fg, sh = "#fafbff", "#141626"
                else:
                    fg, sh = "#10121e", "#b9bdd6"
                canvas.create_text(cx + 1, cy + 1.5, text=GLYPHS[piece],
                                   font=("Segoe UI Symbol", font_size), fill=sh)
                canvas.create_text(cx, cy, text=GLYPHS[piece],
                                   font=("Segoe UI Symbol", font_size), fill=fg)

    # Clean margin coordinates (never crowd pieces!)
    if margin >= 14:
        cfont = (font_mono, 8)
        for i in range(8):
            rank_lbl = str(i + 1) if flipped else str(8 - i)
            file_lbl = "abcdefgh"[7 - i] if flipped else "abcdefgh"[i]
            ry = margin + (i + 0.5) * cell
            fx = margin + (i + 0.5) * cell
            canvas.create_text(margin // 2, ry, text=rank_lbl, fill=FG_MUTED, font=cfont)
            canvas.create_text(fx, size - margin // 2, text=file_lbl, fill=FG_MUTED, font=cfont)

    # Dual-casing glowing arrows (high contrast on both light & dark squares)
    for arrow in arrows:
        fc = 7 - file_of(arrow.from_sq) if flipped else file_of(arrow.from_sq)
        fr = rank_of(arrow.from_sq) if flipped else 7 - rank_of(arrow.from_sq)
        tc = 7 - file_of(arrow.to_sq) if flipped else file_of(arrow.to_sq)
        tr = rank_of(arrow.to_sq) if flipped else 7 - rank_of(arrow.to_sq)
        x0 = margin + (fc + 0.5) * cell
        y0 = margin + (fr + 0.5) * cell
        x1 = margin + (tc + 0.5) * cell
        y1 = margin + (tr + 0.5) * cell
        w_in = max(4, int(cell * 0.1))
        canvas.create_line(x0, y0, x1, y1, arrow="last", fill=BG,
                           width=w_in + 4, arrowshape=(14, 18, 7), capstyle="round")
        canvas.create_line(x0, y0, x1, y1, arrow="last", fill=arrow.color,
                           width=w_in, arrowshape=(12, 16, 6), capstyle="round")


def _export_pgn(moves, start_fen, result="*"):
    headers = [
        '[Event "EliLainChessEng // Wired Session"]',
        '[Site "Local"]',
        f'[Result "{result}"]',
    ]
    if start_fen != Board.START_FEN:
        headers.append('[SetUp "1"]')
        headers.append(f'[FEN "{start_fen}"]')
    body_parts = []
    for idx, uci in enumerate(moves):
        if idx % 2 == 0:
            body_parts.append(f"{idx // 2 + 1}.")
        body_parts.append(uci)
    body_parts.append(result)
    return "\n".join(headers) + "\n\n" + " ".join(body_parts) + "\n"


def _append_journal(path, entry):
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# UI PRIMITIVES (Double-Bezel Cards, Flat Wired Buttons, Status Pills)
# ---------------------------------------------------------------------------
def _card(parent, pad=10, fill_parent=False):
    """Double-bezel hardware card: outer shell -> hairline -> inner core."""
    outer = tk.Frame(parent, bg=SURFACE_1, highlightbackground=BORDER_HAIR,
                     highlightthickness=1, padx=4, pady=4)
    if fill_parent:
        outer.pack(fill="both", expand=True)
    inner = tk.Frame(outer, bg=SURFACE_2, padx=pad, pady=pad)
    inner.pack(fill="both", expand=True)
    return outer, inner


def _eyebrow(parent, text, fg=LAIN_CYAN, font_mono="Consolas"):
    lbl = tk.Label(parent, text=text.upper(), bg=SURFACE_2, fg=fg,
                   font=(font_mono, 7, "bold"))
    return lbl


def _pill(parent, text, bg, fg, font_mono="Consolas", border=None):
    return tk.Label(
        parent, text=text, bg=bg, fg=fg, font=(font_mono, 8, "bold"),
        padx=8, pady=2, highlightbackground=border or fg, highlightthickness=1,
    )


def _btn(parent, text, command, variant="ghost", font_ui="Segoe UI", padx=10, pady=5, width=None):
    palettes = {
        "primary": (LAIN_ROSE, BG, LAIN_ROSE_HOV, LAIN_ROSE),
        "cyan":    (LAIN_CYAN_DIM, LAIN_CYAN, "#235250", LAIN_CYAN),
        "violet":  (LAIN_VIOLET_DIM, "#d8c7ff", "#362b57", LAIN_VIOLET),
        "danger":  ("#33171b", BAD, "#4a2026", BAD),
        "ghost":   (SURFACE_3, FG, "#282842", BORDER_HAIR),
    }
    bg, fg, hov, bdr = palettes.get(variant, palettes["ghost"])
    b = tk.Button(
        parent, text=text, command=command, bg=bg, fg=fg,
        activebackground=hov, activeforeground=fg,
        relief="flat", bd=0, cursor="hand2",
        font=(font_ui, 8, "bold" if variant in ("primary", "cyan") else "normal"),
        padx=padx, pady=pady,
        highlightbackground=bdr, highlightthickness=1,
        width=width,
    )
    b.bind("<Enter>", lambda _e: b.configure(bg=hov) if str(b["state"]) != "disabled" else None)
    b.bind("<Leave>", lambda _e: b.configure(bg=bg) if str(b["state"]) != "disabled" else None)
    return b


# ---------------------------------------------------------------------------
# MAIN APPLICATION
# ---------------------------------------------------------------------------
class ChessCoachApp:
    BOARD_SIZE = 448
    BOARD_MARGIN = 20
    VISION_SIZE = 224
    DRILL_SIZE = 384

    def __init__(self, root: tk.Tk):
        self.root = root
        self.f_ui = _pick_font(root, ("Segoe UI Variable Display", "Segoe UI", "Yu Gothic UI"), "Segoe UI")
        self.f_mono = _pick_font(root, ("Cascadia Mono", "JetBrains Mono", "Fira Code", "Consolas"), "Consolas")

        self.root.title(f"{ENGINE_NAME} {ENGINE_VERSION}  //  THE WIRED")
        self.root.configure(bg=BG)
        self.root.geometry("1120x660")
        self.root.minsize(960, 580)
        self._set_app_icon()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Shared engine state
        self.board = Board()
        self.start_fen = Board.START_FEN
        self.tt = TranspositionTable()
        self.rng = random.Random()
        self.move_history: list[str] = []
        self.last_move: Move | None = None
        self.selected_sq: int | None = None
        self.hover_sq: int | None = None
        self.legal_targets: list[int] = []
        self.arrows: list[Arrow] = []
        self.thinking = False
        self._stop_event = threading.Event()
        self._last_eval_white = 0
        self._last_feedback = ""
        self._pending_best: tuple[Move | None, int] = (None, 0)
        self._pulse_on = False

        # Vision / live screen coach state
        self._live_stop = threading.Event()
        self._live_thread: threading.Thread | None = None
        self._overlay: Overlay | None = None
        self._preview_photo = None
        self._vision_board: Board | None = None

        # Drill state
        self._drill_plan = []
        self._drill_index = 0
        self._drill_score = 0
        self._drill_board = Board()
        self._drill_selected: int | None = None
        self._drill_targets: list[int] = []
        self._drill_arrows: list[Arrow] = []

        # Tk variables
        self.var_mode = tk.StringVar(value="white")
        self.var_behavior = tk.StringVar(value="teacher")
        self.var_preset = tk.StringVar(value="Start Position")
        self.var_limit = tk.BooleanVar(value=True)
        self.var_elo = tk.IntVar(value=1200)
        self.var_turbo = tk.BooleanVar(value=native.is_available())
        self.var_depth = tk.IntVar(value=7 if native.is_available() else 4)
        self.var_book = tk.BooleanVar(value=True)
        self.var_nnue = tk.BooleanVar(value=False)
        self.var_voice = tk.BooleanVar(value=False)
        self.var_auto_hint = tk.BooleanVar(value=True)
        self.var_flipped = tk.BooleanVar(value=False)
        self.var_journal = tk.StringVar(value=DEFAULT_JOURNAL)

        self.var_discuss_src = tk.StringVar(value="play")
        self.var_discuss_speak = tk.BooleanVar(value=False)
        self.var_llm_url = tk.StringVar(value="")
        self.var_llm_key = tk.StringVar(value="")
        self.var_llm_model = tk.StringVar(value="auto")

        self.var_region = tk.StringVar(value="")
        self.var_templates = tk.StringVar(value=DEFAULT_TEMPLATES)
        self.var_live_flipped = tk.BooleanVar(value=False)
        self.var_live_castling = tk.StringVar(value="KQkq")
        self.var_live_depth = tk.IntVar(value=2)
        self.var_live_interval = tk.DoubleVar(value=1.0)
        self.var_live_overlay = tk.BooleanVar(value=True)
        self.var_live_voice = tk.BooleanVar(value=False)

        self._configure_ttk()
        self._build_shell()
        self._bind_shortcuts()
        self._select_tab(0)
        self._refresh_board()
        self._update_status_tab()
        self._seed_analysis()
        self._pulse_loop()

    # -- styling -------------------------------------------------------

    def _set_app_icon(self):
        """Draw a crisp 16x16 Lain Wired icon so Windows doesn't show the Tk feather."""
        try:
            img = tk.PhotoImage(width=16, height=16)
            img.put(BG, to=(0, 0, 16, 16))
            img.put(LAIN_CYAN, to=(2, 2, 14, 3))
            img.put(LAIN_CYAN, to=(2, 13, 14, 14))
            img.put(LAIN_ROSE, to=(4, 4, 8, 8))
            img.put(LAIN_VIOLET, to=(8, 8, 12, 12))
            img.put(FG, to=(8, 4, 12, 8))
            img.put(FG, to=(4, 8, 8, 12))
            self._icon_img = img
            self.root.iconphoto(True, img)
        except Exception:
            pass

    def _configure_ttk(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TCombobox", fieldbackground=SURFACE_3, background=SURFACE_3,
                        foreground=FG, bordercolor=BORDER_HAIR, arrowcolor=LAIN_CYAN,
                        selectbackground=LAIN_VIOLET_DIM, selectforeground=FG)
        style.map("TCombobox", fieldbackground=[("readonly", SURFACE_3)],
                  foreground=[("readonly", FG)])
        style.configure("TEntry", fieldbackground=SURFACE_3, foreground=FG,
                        bordercolor=BORDER_HAIR, insertcolor=LAIN_CYAN)
        self.root.option_add("*TCombobox*Listbox.background", SURFACE_2)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", LAIN_VIOLET_DIM)
        self.root.option_add("*TCombobox*Listbox.selectForeground", LAIN_CYAN)

    # -- chrome: header + custom Wired tab bar + footer ----------------

    def _build_shell(self):
        # Header
        header = tk.Frame(self.root, bg=SURFACE_1, height=48,
                          highlightbackground=BORDER_HAIR, highlightthickness=1)
        header.pack(fill="x")
        header.pack_propagate(False)

        brand = tk.Frame(header, bg=SURFACE_1)
        brand.pack(side="left", padx=14, pady=5)
        eyebrow_row = tk.Frame(brand, bg=SURFACE_1)
        eyebrow_row.pack(anchor="w")
        self.led = tk.Canvas(eyebrow_row, width=8, height=8, bg=SURFACE_1, highlightthickness=0)
        self.led.pack(side="left", padx=(0, 6))
        self._led_id = self.led.create_oval(1, 1, 7, 7, fill=GOOD, outline="")
        tk.Label(eyebrow_row, text=f"PROTOCOL // 07  ·  V{ENGINE_VERSION}",
                 bg=SURFACE_1, fg=LAIN_CYAN, font=(self.f_mono, 7, "bold")).pack(side="left")
        tk.Label(brand, text="ELILAIN CHESS ENGINE",
                 bg=SURFACE_1, fg=FG, font=(self.f_ui, 12, "bold")).pack(anchor="w")

        # Live Telemetry Pills (right side)
        pills = tk.Frame(header, bg=SURFACE_1)
        pills.pack(side="right", padx=12)

        nat_ok = native.is_available()
        self.pill_turbo = _pill(
            pills, "TURBO 58M" if nat_ok else "PYTHON 0x88",
            LAIN_CYAN_DIM if nat_ok else SURFACE_3,
            LAIN_CYAN if nat_ok else FG_SUB, self.f_mono,
        )
        self.pill_turbo.pack(side="left", padx=3)

        self.pill_beh = _pill(pills, "TEACHER", LAIN_VIOLET_DIM, "#d8c7ff", self.f_mono, LAIN_VIOLET)
        self.pill_beh.pack(side="left", padx=3)

        self.pill_elo = _pill(pills, "ELO 1200", LAIN_ROSE_DIM, LAIN_ROSE, self.f_mono, LAIN_ROSE)
        self.pill_elo.pack(side="left", padx=3)

        self.pill_eval = _pill(pills, "EVAL +0.0", SURFACE_3, FG, self.f_mono, BORDER_GLOW)
        self.pill_eval.pack(side="left", padx=3)

        # Custom Segmented Wired Navigation Bar
        self.nav_bar = tk.Frame(self.root, bg=BG, padx=12, pady=5)
        self.nav_bar.pack(fill="x")
        self._tab_names = [
            "01 PLAY & COACH",
            "02 DISCUSS / NAVI",
            "03 VISION / SHARE",
            "04 REVIEW & DRILL",
            "05 SYSTEM / UCI",
        ]
        self._tab_btns: list[tuple[tk.Frame, tk.Label, tk.Frame]] = []
        for idx, label in enumerate(self._tab_names):
            wrap = tk.Frame(self.nav_bar, bg=BG, cursor="hand2")
            wrap.pack(side="left", padx=(0, 5))
            lbl = tk.Label(wrap, text=label, bg=SURFACE_1, fg=FG_SUB,
                           font=(self.f_mono, 8, "bold"), padx=10, pady=5,
                           cursor="hand2")
            lbl.pack()
            line = tk.Frame(wrap, bg=BORDER_HAIR, height=2)
            line.pack(fill="x")
            for w in (wrap, lbl):
                w.bind("<Button-1>", lambda _e, i=idx: self._select_tab(i))
            lbl.bind("<Enter>", lambda _e, i=idx: self._hover_tab(i, True))
            lbl.bind("<Leave>", lambda _e, i=idx: self._hover_tab(i, False))
            self._tab_btns.append((wrap, lbl, line))

        self.lbl_status = tk.Label(
            self.nav_bar, text="READY  //  CLICK A PIECE TO BEGIN",
            bg=BG, fg=FG_MUTED, font=(self.f_mono, 8),
        )
        self.lbl_status.pack(side="right", padx=4)

        # Stacked content host
        self.content = tk.Frame(self.root, bg=BG)
        self.content.pack(fill="both", expand=True, padx=14, pady=(0, 6))

        self.pages = [tk.Frame(self.content, bg=BG) for _ in range(5)]
        self.tab_play, self.tab_discuss, self.tab_live, self.tab_drill, self.tab_info = self.pages
        self._active_tab = 0

        self._build_play_tab()
        self._build_discuss_tab()
        self._build_live_tab()
        self._build_drill_tab()
        self._build_info_tab()

        # Subtle bottom shortcut strip
        footer = tk.Frame(self.root, bg=SURFACE_1, height=24,
                          highlightbackground=BORDER_HAIR, highlightthickness=1)
        footer.pack(fill="x")
        footer.pack_propagate(False)
        tk.Label(
            footer,
            text="  Ctrl+H Hint  ·  Ctrl+Z Undo  ·  Ctrl+F Flip  ·  Ctrl+N New  ·  Ctrl+C Copy FEN  ·  Ctrl+1-5 Tabs  ·  Esc Clear",
            bg=SURFACE_1, fg=FG_MUTED, font=(self.f_mono, 7),
        ).pack(side="left", padx=8)
        tk.Label(
            footer, text="PRESENT DAY, PRESENT TIME  //  MIRA_HUB  ",
            bg=SURFACE_1, fg=LAIN_ROSE, font=(self.f_mono, 7),
        ).pack(side="right", padx=8)

    def _select_tab(self, idx: int):
        self._active_tab = idx
        for i, page in enumerate(self.pages):
            if i == idx:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        for i, (_wrap, lbl, line) in enumerate(self._tab_btns):
            if i == idx:
                lbl.configure(bg=SURFACE_2, fg=LAIN_CYAN)
                line.configure(bg=LAIN_CYAN)
            else:
                lbl.configure(bg=SURFACE_1, fg=FG_SUB)
                line.configure(bg=BORDER_HAIR)

    def _hover_tab(self, idx: int, entering: bool):
        if idx == self._active_tab:
            return
        _wrap, lbl, line = self._tab_btns[idx]
        if entering:
            lbl.configure(bg=SURFACE_3, fg=FG)
            line.configure(bg=LAIN_ROSE)
        else:
            lbl.configure(bg=SURFACE_1, fg=FG_SUB)
            line.configure(bg=BORDER_HAIR)

    def _bind_shortcuts(self):
        self.root.bind("<Control-n>", lambda _e: self.new_game(PRESETS[self.var_preset.get()]))
        self.root.bind("<Control-z>", lambda _e: self._undo_move())
        self.root.bind("<Control-h>", lambda _e: self._request_hint())
        self.root.bind("<Control-f>", lambda _e: self._flip_board())
        self.root.bind("<Control-c>", lambda _e: self._copy_fen() if self._active_tab == 0 else None)
        self.root.bind("<Escape>", lambda _e: self._clear_selection())
        for i in range(5):
            self.root.bind(f"<Control-Key-{i + 1}>", lambda _e, idx=i: self._select_tab(idx))

    def _pulse_loop(self):
        self._pulse_on = not self._pulse_on
        if self.thinking or (self._live_thread is not None and self._live_thread.is_alive()):
            color = LAIN_CYAN if self._pulse_on else LAIN_VIOLET
        else:
            color = GOOD if self._pulse_on else "#2f9454"
        try:
            self.led.itemconfigure(self._led_id, fill=color)
        except Exception:
            return
        self.root.after(650, self._pulse_loop)

    def _sync_pills(self):
        nat_on = self._use_native()
        self.pill_turbo.configure(
            text="TURBO 58M" if nat_on else ("NNUE PY" if self.var_nnue.get() else "PYTHON 0x88"),
            bg=LAIN_CYAN_DIM if nat_on else (LAIN_VIOLET_DIM if self.var_nnue.get() else SURFACE_3),
            fg=LAIN_CYAN if nat_on else ("#d8c7ff" if self.var_nnue.get() else FG_SUB),
        )
        b = self.var_behavior.get()
        self.pill_beh.configure(text=BEHAVIOR_SHORT.get(b, b).upper())
        if self.var_limit.get() and b != "punisher":
            self.pill_elo.configure(text=f"ELO {self.var_elo.get()}")
        else:
            self.pill_elo.configure(text="MAX POWER")

    # -- TAB 1: PLAY & COACH -------------------------------------------

    def _build_play_tab(self):
        # Left hardware bezel: eval bar + board
        left_outer, left = _card(self.tab_play, pad=8)
        left_outer.pack(side="left", padx=(0, 10), pady=2, anchor="n")

        eval_col = tk.Frame(left, bg=SURFACE_2)
        eval_col.pack(side="left", fill="y", padx=(0, 8), pady=(self.BOARD_MARGIN, self.BOARD_MARGIN))
        self.eval_bar = tk.Canvas(
            eval_col, width=18, height=self.BOARD_SIZE - 2 * self.BOARD_MARGIN,
            bg=BG, highlightthickness=1, highlightbackground=BORDER_HAIR,
        )
        self.eval_bar.pack()
        self.lbl_eval = tk.Label(eval_col, text="+0.0", bg=SURFACE_2, fg=LAIN_CYAN,
                                 font=(self.f_mono, 8, "bold"))
        self.lbl_eval.pack(pady=(6, 0))

        self.canvas = tk.Canvas(
            left, width=self.BOARD_SIZE, height=self.BOARD_SIZE,
            bg=SURFACE_1, highlightthickness=0, cursor="hand2",
        )
        self.canvas.pack(side="left")
        self.canvas.bind("<Button-1>", self._on_board_click)
        self.canvas.bind("<Motion>", self._on_board_hover)
        self.canvas.bind("<Leave>", self._on_board_leave)

        # Right side: two stacked double-bezel cards (Controls + Feedback/PV)
        right_col = tk.Frame(self.tab_play, bg=BG)
        right_col.pack(side="left", fill="both", expand=True, pady=2)

        ctrl_outer, ctrl = _card(right_col, pad=9)
        ctrl_outer.pack(fill="x", pady=(0, 6))

        _eyebrow(ctrl, "// engine behavior & elo calibration", LAIN_ROSE, self.f_mono).pack(anchor="w")

        # Behavior segmented buttons
        beh_row = tk.Frame(ctrl, bg=SURFACE_2)
        beh_row.pack(fill="x", pady=(4, 1))
        self._beh_btns: dict[str, tk.Button] = {}
        for b in BEHAVIORS:
            btn = _btn(
                beh_row, BEHAVIOR_SHORT[b],
                lambda name=b: self._set_behavior(name),
                variant="violet" if b == self.var_behavior.get() else "ghost",
                font_ui=self.f_mono, padx=3, pady=3,
            )
            btn.pack(side="left", expand=True, fill="x", padx=1)
            self._beh_btns[b] = btn

        self.lbl_beh_desc = tk.Label(
            ctrl, text=BEHAVIOR_DESC[self.var_behavior.get()],
            bg=SURFACE_2, fg=FG_MUTED, font=(self.f_ui, 7), anchor="w",
        )
        self.lbl_beh_desc.pack(fill="x", pady=(1, 4))

        # Elo preset pills
        preset_row = tk.Frame(ctrl, bg=SURFACE_2)
        preset_row.pack(fill="x", pady=1)
        for _lbl, elo in ELO_PRESETS:
            _btn(preset_row, str(elo), lambda e=elo: self._set_elo_preset(e),
                 font_ui=self.f_mono, padx=2, pady=2).pack(side="left", expand=True, fill="x", padx=1)
        _btn(preset_row, "MAX", self._set_elo_max, variant="cyan",
             font_ui=self.f_mono, padx=4, pady=2).pack(side="left", padx=(2, 0))

        # Elo slider
        elo_hdr = tk.Frame(ctrl, bg=SURFACE_2)
        elo_hdr.pack(fill="x", pady=(4, 0))
        tk.Checkbutton(
            elo_hdr, text="Limit Strength", variable=self.var_limit,
            bg=SURFACE_2, fg=FG_SUB, selectcolor=SURFACE_3,
            activebackground=SURFACE_2, activeforeground=FG,
            font=(self.f_ui, 8), command=self._sync_pills,
        ).pack(side="left")
        self.lbl_elo = tk.Label(elo_hdr, text=f"{self.var_elo.get()} Elo",
                                bg=SURFACE_2, fg=LAIN_ROSE, font=(self.f_mono, 8, "bold"))
        self.lbl_elo.pack(side="right")

        tk.Scale(
            ctrl, from_=MIN_ELO, to=MAX_ELO, orient="horizontal",
            variable=self.var_elo, showvalue=False, bg=SURFACE_2, fg=FG,
            troughcolor=SURFACE_3, activebackground=LAIN_ROSE, highlightthickness=0,
            bd=0, sliderlength=14, width=9, command=self._on_elo_drag,
        ).pack(fill="x", pady=(0, 4))

        # Play as + Position presets
        meta_row = tk.Frame(ctrl, bg=SURFACE_2)
        meta_row.pack(fill="x", pady=1)
        for val, lbl_txt in (("white", "White"), ("black", "Black"), ("analysis", "Study")):
            tk.Radiobutton(
                meta_row, text=lbl_txt, value=val, variable=self.var_mode,
                command=self._on_mode_change, bg=SURFACE_2, fg=FG_SUB,
                selectcolor=SURFACE_3, activebackground=SURFACE_2,
                activeforeground=LAIN_CYAN, font=(self.f_ui, 8, "bold"),
            ).pack(side="left", padx=(0, 4))
        preset_box = ttk.Combobox(meta_row, textvariable=self.var_preset,
                                  values=list(PRESETS.keys()), state="readonly", width=18)
        preset_box.pack(side="right")
        preset_box.bind("<<ComboboxSelected>>", lambda _e: self.new_game(PRESETS[self.var_preset.get()]))

        # Compact toggles row
        opts = tk.Frame(ctrl, bg=SURFACE_2)
        opts.pack(fill="x", pady=(4, 3))
        tk.Label(opts, text="D:", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 7, "bold")).pack(side="left")
        tk.Spinbox(opts, from_=1, to=12, width=3, textvariable=self.var_depth,
                   bg=SURFACE_3, fg=LAIN_CYAN, buttonbackground=SURFACE_3,
                   relief="flat", highlightbackground=BORDER_HAIR, highlightthickness=1,
                   font=(self.f_mono, 8, "bold")).pack(side="left", padx=(2, 6))
        for txt, var, cmd in (
            ("Turbo", self.var_turbo, self._on_turbo_toggle),
            ("Book", self.var_book, None),
            ("NNUE", self.var_nnue, self._toggle_nnue),
            ("Voice", self.var_voice, None),
            ("Arrow", self.var_auto_hint, None),
        ):
            tk.Checkbutton(
                opts, text=txt, variable=var, command=cmd,
                bg=SURFACE_2, fg=FG_SUB, selectcolor=SURFACE_3,
                activebackground=SURFACE_2, activeforeground=FG,
                font=(self.f_ui, 8),
            ).pack(side="left", padx=1)

        # Primary + utility buttons
        a1 = tk.Frame(ctrl, bg=SURFACE_2)
        a1.pack(fill="x", pady=(4, 2))
        _btn(a1, "NEW GAME", lambda: self.new_game(PRESETS[self.var_preset.get()]),
             variant="primary", font_ui=self.f_mono, padx=6, pady=5).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a1, "HINT", self._request_hint, variant="cyan",
             font_ui=self.f_mono, padx=6, pady=5).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a1, "UNDO", self._undo_move, font_ui=self.f_mono, padx=6, pady=5).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a1, "FLIP", self._flip_board, font_ui=self.f_mono, padx=6, pady=5).pack(side="left", expand=True, fill="x", padx=1)

        a2 = tk.Frame(ctrl, bg=SURFACE_2)
        a2.pack(fill="x", pady=1)
        _btn(a2, "Ask Navi →", lambda: self._select_tab(1), variant="violet",
             font_ui=self.f_ui, padx=4, pady=3).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a2, "Load FEN", self._load_fen_dialog, padx=4, pady=3).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a2, "Copy FEN", self._copy_fen, padx=4, pady=3).pack(side="left", expand=True, fill="x", padx=1)
        _btn(a2, "Save PGN", self._save_pgn, padx=4, pady=3).pack(side="left", expand=True, fill="x", padx=1)

        # Coach feedback & telemetry card
        fb_outer, fb = _card(right_col, pad=9)
        fb_outer.pack(fill="both", expand=True)
        _eyebrow(fb, "// coach telemetry & live feedback", LAIN_CYAN, self.f_mono).pack(anchor="w")
        self.txt_coach = tk.Text(
            fb, height=4, wrap="word", bg=SURFACE_3, fg=FG,
            relief="flat", font=(self.f_ui, 8), padx=8, pady=6,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
            insertbackground=LAIN_CYAN,
        )
        self.txt_coach.pack(fill="x", pady=(4, 6))
        self.txt_coach.configure(state="disabled")
        self._set_text(self.txt_coach, "Connected to EliLainChessEng v0.3 // Teacher mode active.\nMake a move — every swing is scored and explained.")

        _eyebrow(fb, "// opening, moves & multi-pv top 3", FG_MUTED, self.f_mono).pack(anchor="w")
        self.txt_moves = tk.Text(
            fb, height=4, wrap="word", bg=SURFACE_3, fg=FG_SUB,
            relief="flat", font=(self.f_mono, 8), padx=8, pady=6,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
        )
        self.txt_moves.pack(fill="both", expand=True, pady=(4, 0))
        self.txt_moves.configure(state="disabled")
        self._set_text(self.txt_moves, "OPENING  ::  Start Position\nAnalyzing top 3 engine lines...")

    # -- TAB 2: DISCUSS / NAVI COACH CHAT ------------------------------

    def _build_discuss_tab(self):
        outer, wrap = _card(self.tab_discuss, pad=14)
        outer.pack(fill="both", expand=True, pady=2)

        top = tk.Frame(wrap, bg=SURFACE_2)
        top.pack(fill="x")
        head = tk.Frame(top, bg=SURFACE_2)
        head.pack(side="left")
        _eyebrow(head, "// navi conversational coach", LAIN_VIOLET, self.f_mono).pack(anchor="w")
        tk.Label(head, text="Discuss the Position", bg=SURFACE_2, fg=FG,
                 font=(self.f_ui, 12, "bold")).pack(anchor="w")

        src_row = tk.Frame(top, bg=SURFACE_2)
        src_row.pack(side="right", pady=4)
        for val, txt in (("play", "Play Board"), ("vision", "Screen-Shared Board")):
            tk.Radiobutton(
                src_row, text=txt, value=val, variable=self.var_discuss_src,
                bg=SURFACE_2, fg=FG_SUB, selectcolor=SURFACE_3,
                activebackground=SURFACE_2, activeforeground=LAIN_CYAN,
                font=(self.f_ui, 8, "bold"),
            ).pack(side="left", padx=6)
        tk.Checkbutton(
            src_row, text="Speak reply", variable=self.var_discuss_speak,
            bg=SURFACE_2, fg=FG_SUB, selectcolor=SURFACE_3,
            activebackground=SURFACE_2, font=(self.f_ui, 8),
        ).pack(side="left", padx=8)

        llm_row = tk.Frame(wrap, bg=SURFACE_2)
        llm_row.pack(fill="x", pady=(10, 6))
        tk.Label(llm_row, text="LLM URL:", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 8)).pack(side="left")
        ttk.Entry(llm_row, textvariable=self.var_llm_url, width=40).pack(side="left", padx=6)
        tk.Label(llm_row, text="Key:", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 8)).pack(side="left")
        ttk.Entry(llm_row, textvariable=self.var_llm_key, width=16, show="*").pack(side="left", padx=6)
        tk.Label(llm_row, text="blank = instant offline engine coach", bg=SURFACE_2,
                 fg=FG_MUTED, font=(self.f_mono, 7)).pack(side="left", padx=4)

        self.txt_chat = tk.Text(
            wrap, wrap="word", bg=BG, fg=FG,
            relief="flat", font=(self.f_ui, 10), padx=14, pady=12,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
            spacing3=4,
        )
        self.txt_chat.pack(fill="both", expand=True, pady=(4, 8))
        self.txt_chat.tag_configure("user", foreground=LAIN_ROSE, font=(self.f_mono, 9, "bold"))
        self.txt_chat.tag_configure("coach", foreground=LAIN_CYAN, font=(self.f_mono, 9, "bold"))
        self.txt_chat.tag_configure("body", foreground=FG, font=(self.f_ui, 10))
        self.txt_chat.tag_configure("muted", foreground=FG_MUTED, font=(self.f_mono, 8))
        self._set_text(
            self.txt_chat,
            "NAVI // Connected to EliLainChessEng 0.3 (Turbo C11 Bitboards).\n"
            "Ask anything about the live board or your screen-shared game.\n"
            "Offline facts always work instantaneously; optional LLM URL adds conversational phrasing.\n",
        )

        chips = tk.Frame(wrap, bg=SURFACE_2)
        chips.pack(fill="x", pady=(0, 8))
        for prompt in (
            "Best move?",
            "Top 3 lines",
            "Threats & hanging?",
            "Why was my last move bad?",
            "Opening & plan",
            "Who's winning?",
        ):
            _btn(chips, prompt, lambda q=prompt: self._ask_coach(q),
                 variant="violet", pady=5).pack(side="left", expand=True, fill="x", padx=2)

        inp = tk.Frame(wrap, bg=SURFACE_2)
        inp.pack(fill="x")
        self.ent_chat = ttk.Entry(inp, font=(self.f_ui, 10))
        self.ent_chat.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=5)
        self.ent_chat.bind("<Return>", lambda _e: self._ask_coach())
        _btn(inp, "TRANSMIT →", self._ask_coach, variant="primary",
             font_ui=self.f_mono, padx=16, pady=7).pack(side="left")

    # -- TAB 3: VISION / SCREEN SHARE ----------------------------------

    def _build_live_tab(self):
        outer, wrap = _card(self.tab_live, pad=14)
        outer.pack(fill="both", expand=True, pady=2)

        _eyebrow(wrap, "// the wired · zero-dependency win32 vision", LAIN_CYAN, self.f_mono).pack(anchor="w")
        tk.Label(wrap, text="Screen Share & Live Overlay Coach", bg=SURFACE_2, fg=FG,
                 font=(self.f_ui, 12, "bold")).pack(anchor="w", pady=(0, 8))

        grid = tk.Frame(wrap, bg=SURFACE_2)
        grid.pack(fill="x", pady=2)

        tk.Label(grid, text="REGION (x,y,w,h)", bg=SURFACE_2, fg=FG_MUTED,
                 font=(self.f_mono, 7, "bold")).grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(grid, textvariable=self.var_region, width=20).grid(row=0, column=1, sticky="w", padx=6)
        _btn(grid, "PICK REGION", self._pick_region, variant="primary", font_ui=self.f_mono, padx=10, pady=4).grid(row=0, column=2, padx=3)
        _btn(grid, "SNAP & ANALYZE", self._snap_once, variant="cyan", font_ui=self.f_mono, padx=10, pady=4).grid(row=0, column=3, padx=3)
        _btn(grid, "Calibrate from Screen", self._calibrate_from_screen, variant="violet", padx=10, pady=4).grid(row=0, column=4, padx=3)

        tk.Label(grid, text="TEMPLATES DIR", bg=SURFACE_2, fg=FG_MUTED,
                 font=(self.f_mono, 7, "bold")).grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(grid, textvariable=self.var_templates, width=20).grid(row=1, column=1, sticky="w", padx=6)
        _btn(grid, "Browse", self._browse_templates, padx=10, pady=4).grid(row=1, column=2, sticky="ew", padx=3)
        _btn(grid, "Calibrate PNG", self._calibrate_dialog, padx=10, pady=4).grid(row=1, column=3, sticky="ew", padx=3)
        _btn(grid, "Discuss Frame →", self._send_vision_to_discuss, variant="violet", padx=10, pady=4).grid(row=1, column=4, sticky="ew", padx=3)

        opts = tk.Frame(wrap, bg=SURFACE_2)
        opts.pack(fill="x", pady=8)
        for txt, var in (
            ("Click-through overlay arrows", self.var_live_overlay),
            ("Voice coaching", self.var_live_voice),
            ("Flipped (Black bottom)", self.var_live_flipped),
        ):
            tk.Checkbutton(opts, text=txt, variable=var, bg=SURFACE_2, fg=FG_SUB,
                           selectcolor=SURFACE_3, activebackground=SURFACE_2,
                           font=(self.f_ui, 8)).pack(side="left", padx=(0, 12))
        tk.Label(opts, text="Castling:", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 8)).pack(side="left")
        ttk.Entry(opts, textvariable=self.var_live_castling, width=6).pack(side="left", padx=(4, 12))
        tk.Label(opts, text="Interval(s):", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 8)).pack(side="left")
        tk.Spinbox(opts, from_=0.2, to=5.0, increment=0.2, width=4, textvariable=self.var_live_interval,
                   bg=SURFACE_3, fg=LAIN_CYAN, relief="flat", highlightbackground=BORDER_HAIR,
                   highlightthickness=1, font=(self.f_mono, 8)).pack(side="left", padx=4)

        ctrl = tk.Frame(wrap, bg=SURFACE_2)
        ctrl.pack(fill="x", pady=(0, 8))
        self.btn_live_start = _btn(ctrl, "▶ START SCREEN SHARE COACH", self._start_live,
                                   variant="primary", font_ui=self.f_mono, padx=14, pady=6)
        self.btn_live_start.pack(side="left", padx=(0, 6))
        self.btn_live_stop = _btn(ctrl, "■ STOP", self._stop_live,
                                  variant="danger", font_ui=self.f_mono, padx=12, pady=6)
        self.btn_live_stop.configure(state="disabled")
        self.btn_live_stop.pack(side="left", padx=(0, 12))
        self.lbl_vision_info = tk.Label(ctrl, text="NO FRAME CAPTURED YET", bg=SURFACE_2,
                                        fg=FG_MUTED, font=(self.f_mono, 8))
        self.lbl_vision_info.pack(side="left")

        vis_row = tk.Frame(wrap, bg=SURFACE_2)
        vis_row.pack(fill="both", expand=True)

        cap_box = tk.Frame(vis_row, bg=SURFACE_1, highlightbackground=BORDER_HAIR,
                           highlightthickness=1, padx=6, pady=6)
        cap_box.pack(side="left", padx=(0, 10), anchor="n")
        tk.Label(cap_box, text="CAPTURED REGION", bg=SURFACE_1, fg=LAIN_CYAN,
                 font=(self.f_mono, 7, "bold")).pack(anchor="w", pady=(0, 4))
        self.vision_canvas = tk.Canvas(cap_box, width=self.VISION_SIZE, height=self.VISION_SIZE,
                                       bg=BG, highlightthickness=1, highlightbackground=BORDER_HAIR)
        self.vision_canvas.pack()

        rec_box = tk.Frame(vis_row, bg=SURFACE_1, highlightbackground=BORDER_HAIR,
                           highlightthickness=1, padx=6, pady=6)
        rec_box.pack(side="left", padx=(0, 10), anchor="n")
        tk.Label(rec_box, text="RECOGNIZED BOARD", bg=SURFACE_1, fg=LAIN_ROSE,
                 font=(self.f_mono, 7, "bold")).pack(anchor="w", pady=(0, 4))
        self.rec_canvas = tk.Canvas(rec_box, width=self.VISION_SIZE, height=self.VISION_SIZE,
                                    bg=BG, highlightthickness=1, highlightbackground=BORDER_HAIR)
        self.rec_canvas.pack()

        log_box = tk.Frame(vis_row, bg=SURFACE_2)
        log_box.pack(side="left", fill="both", expand=True)
        _eyebrow(log_box, "// vision stream log", FG_MUTED, self.f_mono).pack(anchor="w", pady=(0, 4))
        self.txt_live = tk.Text(
            log_box, wrap="word", bg=BG, fg=FG_SUB,
            relief="flat", font=(self.f_mono, 9), padx=10, pady=8,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
        )
        self.txt_live.pack(fill="both", expand=True)
        self.txt_live.configure(state="disabled")

    # -- TAB 4: REVIEW & DRILL -----------------------------------------

    def _build_drill_tab(self):
        left_outer, left = _card(self.tab_drill, pad=10)
        left_outer.pack(side="left", padx=(0, 10), pady=2, anchor="n")
        self.drill_canvas = tk.Canvas(left, width=self.DRILL_SIZE, height=self.DRILL_SIZE,
                                      bg=SURFACE_1, highlightthickness=0, cursor="hand2")
        self.drill_canvas.pack()
        self.drill_canvas.bind("<Button-1>", self._on_drill_click)

        right_outer, right = _card(self.tab_drill, pad=14)
        right_outer.pack(side="left", fill="both", expand=True, pady=2)
        _eyebrow(right, "// mistake journal · spaced practice", LAIN_ROSE, self.f_mono).pack(anchor="w")
        tk.Label(right, text="Review & Interactive Drills", bg=SURFACE_2, fg=FG,
                 font=(self.f_ui, 12, "bold")).pack(anchor="w", pady=(0, 8))

        jrow = tk.Frame(right, bg=SURFACE_2)
        jrow.pack(fill="x", pady=4)
        ttk.Entry(jrow, textvariable=self.var_journal).pack(side="left", fill="x", expand=True, padx=(0, 6))
        _btn(jrow, "Browse", self._browse_journal).pack(side="left", padx=2)
        _btn(jrow, "LOAD", self._load_drills, variant="primary", font_ui=self.f_mono).pack(side="left", padx=2)

        self.lbl_drill_status = tk.Label(right, text="Load a journal to drill your real mistakes.",
                                         bg=SURFACE_2, fg=LAIN_CYAN, font=(self.f_mono, 8))
        self.lbl_drill_status.pack(anchor="w", pady=(6, 8))

        ans = tk.Frame(right, bg=SURFACE_2)
        ans.pack(fill="x", pady=4)
        tk.Label(ans, text="MOVE:", bg=SURFACE_2, fg=FG_MUTED, font=(self.f_mono, 8)).pack(side="left")
        self.ent_drill = ttk.Entry(ans, width=14)
        self.ent_drill.pack(side="left", padx=6, ipady=3)
        self.ent_drill.bind("<Return>", lambda _e: self._submit_drill_text())
        _btn(ans, "SUBMIT", self._submit_drill_text, variant="cyan", font_ui=self.f_mono).pack(side="left", padx=3)
        _btn(ans, "NEXT →", self._next_drill, font_ui=self.f_mono).pack(side="left", padx=3)

        self.txt_drill = tk.Text(
            right, wrap="word", bg=BG, fg=FG,
            relief="flat", font=(self.f_ui, 9), padx=12, pady=10,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
        )
        self.txt_drill.pack(fill="both", expand=True, pady=(10, 0))
        self.txt_drill.configure(state="disabled")
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    margin=18, font_mono=self.f_mono)

    # -- TAB 5: SYSTEM / UCI -------------------------------------------

    def _build_info_tab(self):
        outer, wrap = _card(self.tab_info, pad=16)
        outer.pack(fill="both", expand=True, pady=2)
        _eyebrow(wrap, "// diagnostics · uci protocol · benchmarks", LAIN_CYAN, self.f_mono).pack(anchor="w")
        tk.Label(wrap, text=f"{ENGINE_NAME} v{ENGINE_VERSION} — System Telemetry",
                 bg=SURFACE_2, fg=FG, font=(self.f_ui, 12, "bold")).pack(anchor="w", pady=(0, 8))

        self.txt_info = tk.Text(
            wrap, wrap="word", bg=BG, fg=FG_SUB,
            relief="flat", font=(self.f_mono, 9), padx=14, pady=12,
            highlightbackground=BORDER_HAIR, highlightthickness=1,
        )
        self.txt_info.pack(fill="both", expand=True, pady=(0, 10))
        self.txt_info.configure(state="disabled")

        row = tk.Frame(wrap, bg=SURFACE_2)
        row.pack(fill="x")
        _btn(row, "▶ RUN TURBO SELF-TEST (perft 5 + search 8)", self._run_selftest,
             variant="primary", font_ui=self.f_mono, padx=14, pady=7).pack(side="left", padx=(0, 8))
        _btn(row, "REFRESH STATUS", self._update_status_tab, variant="cyan",
             font_ui=self.f_mono, padx=12, pady=7).pack(side="left")

    # -- helpers -------------------------------------------------------

    def _set_text(self, widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _append_text(self, widget, line):
        widget.configure(state="normal")
        widget.insert("end", line + "\n")
        widget.see("end")
        widget.configure(state="disabled")

    def _append_chat(self, speaker, tag, text):
        self.txt_chat.configure(state="normal")
        self.txt_chat.insert("end", f"\n{speaker}\n", tag)
        self.txt_chat.insert("end", f"{text}\n", "body")
        self.txt_chat.see("end")
        self.txt_chat.configure(state="disabled")

    def _say(self, text, force=False):
        if force or self.var_voice.get():
            tts.speak(text, async_mode=True)

    def _refresh_board(self):
        _draw_board(
            self.canvas, self.board, self.BOARD_SIZE,
            flipped=self.var_flipped.get(),
            selected=self.selected_sq,
            legal_targets=self.legal_targets,
            last_move=self.last_move,
            arrows=self.arrows,
            hover_sq=self.hover_sq,
            margin=self.BOARD_MARGIN,
            font_mono=self.f_mono,
        )
        self._draw_eval_bar()
        self._sync_pills()

    def _draw_eval_bar(self):
        h = self.BOARD_SIZE - 2 * self.BOARD_MARGIN
        self.eval_bar.delete("all")
        cp = max(-1000, min(1000, self._last_eval_white))
        white_frac = 0.5 + (cp / 2000.0)
        white_h = int(h * white_frac)
        if self.var_flipped.get():
            self.eval_bar.create_rectangle(0, 0, 18, white_h, fill="#eef0f8", outline="")
            self.eval_bar.create_rectangle(0, white_h, 18, h, fill="#191a2a", outline="")
        else:
            self.eval_bar.create_rectangle(0, 0, 18, h - white_h, fill="#191a2a", outline="")
            self.eval_bar.create_rectangle(0, h - white_h, 18, h, fill="#eef0f8", outline="")
        # Glowing Wired equilibrium line
        self.eval_bar.create_line(0, h // 2, 18, h // 2, fill=LAIN_CYAN, width=1)
        if abs(self._last_eval_white) >= MATE_THRESHOLD:
            txt = score_to_uci(self._last_eval_white).replace("mate ", "M")
        else:
            txt = f"{self._last_eval_white / 100:+.1f}"
        self.lbl_eval.configure(text=txt, fg=LAIN_CYAN if self._last_eval_white >= 0 else LAIN_ROSE)
        self.pill_eval.configure(text=f"EVAL {txt}")

    def _refresh_moves_box(self, pv_text="", top3_text=""):
        lines = []
        for i in range(0, len(self.move_history), 2):
            num = i // 2 + 1
            w = self.move_history[i]
            b = self.move_history[i + 1] if i + 1 < len(self.move_history) else ""
            lines.append(f"{num}. {w} {b}".rstrip())
        parts = []
        opening = book.opening_name(self.board)
        if opening:
            parts.append(f"OPENING  ::  {opening}")
        parts.append("  ".join(lines) if lines else "(no moves played yet)")
        if pv_text:
            parts.append(f"\nPV    ::  {pv_text}")
        if top3_text:
            parts.append(f"TOP 3 ::  {top3_text}")
        self._set_text(self.txt_moves, "\n".join(parts))

    # -- behavior / elo ------------------------------------------------

    def _set_behavior(self, name: str):
        self.var_behavior.set(name)
        self.lbl_beh_desc.configure(text=BEHAVIOR_DESC[name])
        for b, btn in self._beh_btns.items():
            if b == name:
                btn.configure(bg=LAIN_VIOLET_DIM, fg="#d8c7ff", highlightbackground=LAIN_VIOLET)
            else:
                btn.configure(bg=SURFACE_3, fg=FG, highlightbackground=BORDER_HAIR)
        self.var_limit.set(name != "punisher")
        self._sync_pills()
        self.lbl_status.configure(text=f"BEHAVIOR  //  {name.upper()}")

    def _on_elo_drag(self, _val):
        self.lbl_elo.configure(text=f"{self.var_elo.get()} Elo")
        self._sync_pills()

    def _set_elo_preset(self, elo: int):
        self.var_limit.set(True)
        self.var_elo.set(elo)
        self.lbl_elo.configure(text=f"{elo} Elo")
        self._sync_pills()
        self.lbl_status.configure(text=f"TARGET  //  {elo} ELO ({self.var_behavior.get().upper()})")

    def _set_elo_max(self):
        self.var_limit.set(False)
        self.var_elo.set(MAX_ELO)
        self.lbl_elo.configure(text="MAX")
        self._sync_pills()
        self.lbl_status.configure(text="TARGET  //  MAX ENGINE POWER")

    def _on_turbo_toggle(self):
        self._sync_pills()
        self._update_status_tab()

    def _current_strength(self):
        behavior = self.var_behavior.get()
        if not self.var_limit.get() and behavior in ("normal", "punisher"):
            return None
        return from_elo(self.var_elo.get(), behavior)

    def _use_native(self):
        return self.var_turbo.get() and not self.var_nnue.get() and native.is_available()

    # -- play & coach --------------------------------------------------

    def new_game(self, fen=Board.START_FEN):
        self._stop_event.set()
        self.thinking = False
        try:
            self.board = Board(fen)
        except ValueError as error:
            messagebox.showerror("Invalid FEN", str(error))
            return
        self.start_fen = fen
        self.tt.clear()
        self.move_history.clear()
        self.last_move = None
        self.selected_sq = None
        self.legal_targets = []
        self.arrows = []
        self._pending_best = (None, 0)
        self._last_eval_white = 0
        self._last_feedback = ""
        self.var_flipped.set(self.var_mode.get() == "black")
        mode_lbl = f"{self.var_behavior.get().upper()} · {self.var_elo.get() if self.var_limit.get() else 'MAX'}"
        self._set_text(self.txt_coach, f"Session initialized ({mode_lbl}).\nMake your move — every swing is scored and explained.")
        self._refresh_board()
        self._refresh_moves_box()
        if self._is_engine_turn():
            self._start_engine_move()
        else:
            self._seed_analysis()

    def _on_mode_change(self):
        if self.var_mode.get() == "black":
            self.var_flipped.set(True)
        elif self.var_mode.get() == "white":
            self.var_flipped.set(False)
        self._refresh_board()
        if self._is_engine_turn() and not self.thinking:
            self._start_engine_move()

    def _is_engine_turn(self):
        mode = self.var_mode.get()
        if mode == "analysis":
            return False
        return (mode == "white" and self.board.side_to_move == BLACK) or \
               (mode == "black" and self.board.side_to_move == WHITE)

    def _toggle_nnue(self):
        if self.var_nnue.get():
            try:
                net = nnue.load(DEFAULT_NNUE, backend="auto")
                self.lbl_status.configure(text=f"NNUE ONLINE  //  {net.backend.upper()}")
            except Exception as error:
                self.var_nnue.set(False)
                messagebox.showerror("NNUE Error", str(error))
        else:
            nnue.clear()
            self.lbl_status.configure(text="NNUE OFF  //  TURBO / CLASSICAL ACTIVE")
        self._sync_pills()
        self._update_status_tab()

    def _flip_board(self):
        self.var_flipped.set(not self.var_flipped.get())
        self._refresh_board()

    def _clear_selection(self):
        self.selected_sq = None
        self.legal_targets = []
        self._refresh_board()

    def _undo_move(self):
        if self.thinking:
            return
        steps = 2 if (self.var_mode.get() != "analysis" and len(self.move_history) >= 2) else 1
        for _ in range(min(steps, len(self.move_history))):
            self.board.unmake_move()
            self.move_history.pop()
        self.last_move = None
        self.selected_sq = None
        self.legal_targets = []
        self.arrows = []
        self._refresh_board()
        self._seed_analysis()

    def _load_fen_dialog(self):
        win = tk.Toplevel(self.root)
        win.title("Load FEN")
        win.configure(bg=SURFACE_2, padx=14, pady=12)
        tk.Label(win, text="PASTE FEN", bg=SURFACE_2, fg=LAIN_CYAN,
                 font=(self.f_mono, 8, "bold")).pack(anchor="w", pady=(0, 6))
        var = tk.StringVar(value=self.board.to_fen())
        ent = ttk.Entry(win, textvariable=var, width=62)
        ent.pack(ipady=4)
        ent.focus_set()
        _btn(win, "LOAD POSITION", lambda: (self.new_game(var.get().strip()), win.destroy()),
             variant="primary", font_ui=self.f_mono, pady=6).pack(pady=(10, 0), fill="x")

    def _copy_fen(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.board.to_fen())
        self.lbl_status.configure(text="FEN COPIED TO CLIPBOARD")

    def _save_pgn(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".pgn", filetypes=[("PGN files", "*.pgn"), ("All files", "*.*")]
        )
        if path:
            Path(path).write_text(_export_pgn(self.move_history, self.start_fen), encoding="utf-8")
            self.lbl_status.configure(text=f"SAVED PGN  //  {Path(path).name}")

    def _pick_promotion(self):
        win = tk.Toplevel(self.root)
        win.title("Promote Pawn")
        win.configure(bg=SURFACE_2, padx=14, pady=14)
        win.transient(self.root)
        win.grab_set()
        choice = {"p": "Q"}
        for code, name in (("Q", "♕ Queen"), ("R", "♖ Rook"), ("B", "♗ Bishop"), ("N", "♘ Knight")):
            _btn(win, name, lambda c=code: (choice.__setitem__("p", c), win.destroy()),
                 variant="cyan" if code == "Q" else "ghost", padx=12, pady=8).pack(side="left", padx=4)
        self.root.wait_window(win)
        return choice["p"]

    def _on_board_hover(self, event):
        sq = _square_at(event.x, event.y, self.BOARD_SIZE, self.var_flipped.get(), self.BOARD_MARGIN)
        if sq != self.hover_sq:
            self.hover_sq = sq
            self._refresh_board()

    def _on_board_leave(self, _event):
        if self.hover_sq is not None:
            self.hover_sq = None
            self._refresh_board()

    def _on_board_click(self, event):
        if self.thinking or self._is_engine_turn():
            return
        sq = _square_at(event.x, event.y, self.BOARD_SIZE, self.var_flipped.get(), self.BOARD_MARGIN)
        if sq is None:
            return
        legal = generate_legal_moves(self.board)
        if self.selected_sq is not None:
            matches = [m for m in legal if m.from_sq == self.selected_sq and m.to_sq == sq]
            if matches:
                chosen = matches[0]
                if len(matches) > 1:
                    promo = self._pick_promotion()
                    chosen = next((m for m in matches if m.promo == promo), matches[0])
                self._play_human_move(chosen)
                return
        piece = self.board.squares[sq]
        if piece is not None and piece_color(piece) == self.board.side_to_move:
            self.selected_sq = sq
            self.legal_targets = [m.to_sq for m in legal if m.from_sq == sq]
        else:
            self.selected_sq = None
            self.legal_targets = []
        self._refresh_board()

    def _seed_analysis(self):
        if not generate_legal_moves(self.board):
            self._handle_game_over()
            return
        fen = self.board.to_fen()
        depth = max(1, min(10 if self._use_native() else 4, self.var_depth.get()))
        use_n = self._use_native()

        def worker():
            res = native.turbo_search(Board(fen), max_depth=depth, tt=self.tt,
                                      exact_root=True, multi_pv=3, use_native=use_n)
            self.root.after(0, lambda: self._on_seed_done(fen, res))

        threading.Thread(target=worker, daemon=True).start()

    def _on_seed_done(self, fen, res):
        if self.board.to_fen() != fen:
            return
        self._pending_best = (res.best_move, res.score)
        self._last_eval_white = res.score if self.board.side_to_move == WHITE else -res.score
        self._draw_eval_bar()
        pv = " ".join(str(m) for m in res.pv) if res.pv else ""
        top3 = "  |  ".join(f"{mv} ({score_to_uci(sc)})" for sc, mv in res.root_scores[:3])
        self._refresh_moves_box(pv, top3)

    def _play_human_move(self, move: Move):
        prev_board = Board(self.board.to_fen())
        prev_fen = prev_board.to_fen()
        prev_best, prev_score = self._pending_best

        self.board.make_move(move)
        self.move_history.append(str(move))
        self.last_move = move
        self.selected_sq = None
        self.legal_targets = []
        self.arrows = []
        self._refresh_board()
        self._score_and_reply(prev_board, prev_fen, move, prev_best, prev_score)

    def _score_and_reply(self, prev_board, prev_fen, played, prev_best, prev_score):
        if not generate_legal_moves(self.board):
            self._handle_game_over()
            return

        self.thinking = True
        self._stop_event = threading.Event()
        stop_ev = self._stop_event
        depth = max(1, min(12 if self._use_native() else 6, self.var_depth.get()))
        strength = self._current_strength()
        engine_turn = self._is_engine_turn()
        use_book = self.var_book.get()
        use_n = self._use_native()
        cur_fen = self.board.to_fen()
        self.lbl_status.configure(text="ANALYZING  //  THE WIRED...")

        def worker():
            coach_res = native.turbo_search(Board(cur_fen), max_depth=depth, stop_event=stop_ev,
                                            tt=self.tt, exact_root=True, multi_pv=3, use_native=use_n)
            play_res = coach_res
            if engine_turn:
                play_res = native.turbo_search(
                    Board(cur_fen), max_depth=depth, stop_event=stop_ev,
                    tt=self.tt, strength=strength, rng=self.rng,
                    exact_root=True, use_book=use_book, multi_pv=3, use_native=use_n,
                )
            self.root.after(0, lambda: self._finish_turn(
                prev_board, prev_fen, played, prev_best, prev_score,
                coach_res, play_res, engine_turn, strength,
            ))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_turn(self, prev_board, prev_fen, played, prev_best, prev_score,
                     coach_res, play_res, engine_turn, strength):
        self.thinking = False
        lines = []

        if prev_best is not None and abs(prev_score) < MATE_THRESHOLD and abs(coach_res.score) < MATE_THRESHOLD:
            loss = max(0, prev_score + coach_res.score)
            if str(played) == str(prev_best):
                msg = f"✓ OPTIMAL: {played} matched the engine's top move."
                lines.append(msg)
                self._last_feedback = msg
            elif loss >= MISTAKE_THRESHOLD:
                explanation = explain_mistake(prev_board, played, prev_best, loss)
                tag = "✗ BLUNDER: " if loss >= BLUNDER_THRESHOLD else "! INACCURACY: "
                lines.append(tag + explanation)
                self._last_feedback = explanation
                if self.var_auto_hint.get():
                    self.arrows = [
                        Arrow(played.from_sq, played.to_sq, color=BAD),
                        Arrow(prev_best.from_sq, prev_best.to_sq, color=LAIN_CYAN),
                    ]
                try:
                    _append_journal(self.var_journal.get(), {
                        "fen": prev_fen, "played": str(played), "best": str(prev_best), "loss": loss,
                    })
                except OSError:
                    pass
                self._say(explanation)
            else:
                msg = f"• {played} played (Δ {loss / 100:.1f} pawns). Engine preferred {prev_best}."
                lines.append(msg)
                self._last_feedback = msg

        if engine_turn and play_res.best_move is not None:
            best_for_engine = play_res.root_scores[0] if play_res.root_scores else (coach_res.score, coach_res.best_move)
            eng_move = play_res.best_move
            eng_board_before = Board(self.board.to_fen())
            self.board.make_move(eng_move)
            self.move_history.append(str(eng_move))
            self.last_move = eng_move

            if strength is not None and best_for_engine[1] is not None and str(eng_move) != str(best_for_engine[1]):
                eng_loss = max(0, best_for_engine[0] - play_res.score)
                msg = explain_mistake(eng_board_before, eng_move, best_for_engine[1], eng_loss)
                lines.append(f"◆ ENGINE ({strength.behavior.upper()}, {strength.elo}) SLIPPED: {msg}")
                if strength.behavior == "teacher":
                    self._say(f"I played {eng_move} — try to spot my mistake!")
            else:
                tag = f"{strength.behavior.upper()}, {strength.elo}" if strength else "MAX"
                lines.append(f"◆ ENGINE ({tag}): {eng_move} ({score_to_uci(play_res.score)}) · {play_res.nodes:,} nodes · {play_res.time * 1000:.0f} ms")

            self._pending_best = (None, 0)
            self._seed_analysis()
        else:
            self._pending_best = (coach_res.best_move, coach_res.score)
            self._last_eval_white = coach_res.score if self.board.side_to_move == WHITE else -coach_res.score

        self._set_text(self.txt_coach, "\n\n".join(lines) or f"Moved {played}.")
        self._refresh_board()
        pv = " ".join(str(m) for m in coach_res.pv) if coach_res.pv else ""
        top3 = "  |  ".join(f"{mv} ({score_to_uci(sc)})" for sc, mv in coach_res.root_scores[:3])
        self._refresh_moves_box(pv, top3)

        if not generate_legal_moves(self.board):
            self._handle_game_over()
        else:
            side = "WHITE" if self.board.side_to_move == WHITE else "BLACK"
            self.lbl_status.configure(text=f"{side} TO MOVE")

    def _start_engine_move(self):
        if self.thinking:
            return
        self.thinking = True
        self._stop_event = threading.Event()
        depth = max(1, min(12 if self._use_native() else 6, self.var_depth.get()))
        strength = self._current_strength()
        use_book = self.var_book.get()
        use_n = self._use_native()
        fen = self.board.to_fen()
        self.lbl_status.configure(text="ENGINE THINKING...")

        def worker():
            res = native.turbo_search(Board(fen), max_depth=depth, stop_event=self._stop_event,
                                      tt=self.tt, strength=strength, rng=self.rng,
                                      exact_root=True, use_book=use_book, multi_pv=3, use_native=use_n)
            self.root.after(0, lambda: self._on_engine_move(fen, res, strength))

        threading.Thread(target=worker, daemon=True).start()

    def _on_engine_move(self, fen, res, strength):
        self.thinking = False
        if self.board.to_fen() != fen or res.best_move is None:
            return
        self.board.make_move(res.best_move)
        self.move_history.append(str(res.best_move))
        self.last_move = res.best_move
        tag = f"{strength.behavior.upper()}, {strength.elo}" if strength else "MAX"
        self._set_text(self.txt_coach, f"◆ ENGINE ({tag}): {res.best_move} ({score_to_uci(res.score)})")
        self._refresh_board()
        self._seed_analysis()

    def _request_hint(self):
        if self.thinking or not generate_legal_moves(self.board):
            return
        depth = max(1, min(12 if self._use_native() else 6, self.var_depth.get()))
        use_n = self._use_native()
        fen = self.board.to_fen()
        self.lbl_status.configure(text="COMPUTING HINT...")

        def worker():
            res = native.turbo_search(Board(fen), max_depth=depth, tt=self.tt,
                                      exact_root=True, multi_pv=3, use_native=use_n)
            self.root.after(0, lambda: self._show_hint(fen, res))

        threading.Thread(target=worker, daemon=True).start()

    def _show_hint(self, fen, res):
        if self.board.to_fen() != fen or res.best_move is None:
            return
        self.arrows = [Arrow(res.best_move.from_sq, res.best_move.to_sq, color=LAIN_CYAN)]
        pv = " ".join(str(m) for m in res.pv) if res.pv else str(res.best_move)
        top3 = "  |  ".join(f"{mv} ({score_to_uci(sc)})" for sc, mv in res.root_scores[:3])
        self._set_text(self.txt_coach, f"HINT: {res.best_move} ({score_to_uci(res.score)})\nPV: {pv}\nTOP 3: {top3}")
        self._refresh_board()
        self._refresh_moves_box(pv, top3)
        self._say(f"Try {res.best_move}")
        self.lbl_status.configure(text=f"HINT  //  {res.best_move}")

    def _handle_game_over(self):
        if self.board.in_check(self.board.side_to_move):
            winner = "BLACK" if self.board.side_to_move == WHITE else "WHITE"
            msg = f"CHECKMATE  //  {winner} WINS"
        else:
            msg = "STALEMATE  //  DRAW"
        self.lbl_status.configure(text=msg)
        self._append_text(self.txt_coach, "\n" + msg)
        self._say(msg)

    # -- discuss / navi ------------------------------------------------

    def _ask_coach(self, preset_q=None):
        question = preset_q if preset_q is not None else self.ent_chat.get().strip()
        if not question:
            return
        if preset_q is None:
            self.ent_chat.delete(0, "end")

        src = self.var_discuss_src.get()
        if src == "vision" and self._vision_board is not None:
            target_board = Board(self._vision_board.to_fen())
            label = "VISION"
        else:
            target_board = Board(self.board.to_fen())
            label = "PLAY"

        self._append_chat(f"YOU // {label}", "user", question)
        depth = max(1, min(8 if self._use_native() else 4, self.var_depth.get()))
        llm_url = self.var_llm_url.get().strip()
        api_key = self.var_llm_key.get().strip()
        model = self.var_llm_model.get().strip() or "auto"
        last_fb = self._last_feedback

        def worker():
            reply, _facts, mode = discuss(
                target_board, question, depth=depth, tt=self.tt,
                last_feedback=last_fb, llm_url=llm_url, api_key=api_key, model=model,
            )
            self.root.after(0, lambda: self._on_discuss_reply(reply, mode))

        threading.Thread(target=worker, daemon=True).start()

    def _on_discuss_reply(self, reply, mode):
        tag = "NAVI // LLM" if mode == "llm" else "NAVI // ENGINE"
        self._append_chat(tag, "coach", reply)
        if self.var_discuss_speak.get():
            tts.speak(reply, async_mode=True)

    # -- vision / screen share -----------------------------------------

    def _pick_region(self):
        self.root.withdraw()
        try:
            region = select_region()
        finally:
            self.root.deiconify()
        if region is not None:
            x, y, w, h = region
            self.var_region.set(f"{x},{y},{w},{h}")
            self._append_text(self.txt_live, f"[REGION] {x},{y},{w},{h}")

    def _browse_templates(self):
        path = filedialog.askdirectory()
        if path:
            self.var_templates.set(path)

    def _show_vision_frame(self, image, rec_board=None, best_move=None, theme=None, conf=None):
        try:
            self._preview_photo = _image_to_ppm_photo(image, max_size=self.VISION_SIZE)
            self.vision_canvas.delete("all")
            self.vision_canvas.create_image(
                self.VISION_SIZE // 2, self.VISION_SIZE // 2,
                image=self._preview_photo,
            )
        except Exception:
            pass
        if rec_board is not None:
            self._vision_board = rec_board
            arrows = [Arrow(best_move.from_sq, best_move.to_sq, color=LAIN_CYAN)] if best_move else []
            _draw_board(self.rec_canvas, rec_board, self.VISION_SIZE,
                        flipped=self.var_live_flipped.get(), arrows=arrows,
                        margin=14, font_mono=self.f_mono)
        info_bits = []
        if theme:
            info_bits.append(f"THEME: {theme}")
        if conf is not None:
            info_bits.append(f"CONF: {conf * 100:.0f}%")
        if best_move is not None:
            info_bits.append(f"BEST: {best_move}")
        if info_bits:
            self.lbl_vision_info.configure(text="  |  ".join(info_bits), fg=LAIN_CYAN)

    def _snap_once(self):
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'PICK REGION' first.")
            return
        frame = capture_region(x, y, w, h)
        self._show_vision_frame(frame)
        try:
            templates = load_templates(self.var_templates.get())
            rec = recognize(
                frame, templates,
                flipped=self.var_live_flipped.get(),
                castling=self.var_live_castling.get().strip() or "-",
            )
            board = Board(rec.fen)
            res = native.turbo_search(
                board,
                max_depth=max(1, self.var_live_depth.get() + 4 if self._use_native() else self.var_live_depth.get()),
                tt=self.tt, use_native=self._use_native(),
            )
            confs = [c for c in rec.confidences if c is not None] if hasattr(rec, "confidences") else []
            avg_conf = (sum(confs) / len(confs)) if confs else None
            self._show_vision_frame(frame, board, res.best_move, getattr(rec, "theme", None), avg_conf)
            self._append_text(self.txt_live, f"[SNAP] {rec.fen}\n       BEST {res.best_move} ({score_to_uci(res.score)})")
            if self.var_live_voice.get() and res.best_move:
                tts.speak(f"Best move is {res.best_move}", async_mode=True)
        except Exception as error:
            self._append_text(self.txt_live, f"[CAPTURED] Calibrate a theme to recognize pieces: {error}")

    def _send_vision_to_discuss(self):
        if self._vision_board is None:
            messagebox.showinfo("No frame yet", "Click 'SNAP & ANALYZE' or start Live Screen Share first.")
            return
        self.var_discuss_src.set("vision")
        self._select_tab(1)
        self._ask_coach("Best move?")

    def _calibrate_from_screen(self):
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'PICK REGION' around the board first.")
            return
        frame = capture_region(x, y, w, h)
        self._show_vision_frame(frame)
        self._open_calibrate_modal(frame)

    def _calibrate_dialog(self):
        img_path = filedialog.askopenfilename(
            title="Select a PNG screenshot of a known board position",
            filetypes=[("PNG images", "*.png")],
        )
        if img_path:
            self._open_calibrate_modal(load_png(img_path))

    def _open_calibrate_modal(self, image):
        win = tk.Toplevel(self.root)
        win.title("Calibrate Piece Theme")
        win.configure(bg=SURFACE_2, padx=14, pady=12)
        var_theme = tk.StringVar(value="chesscom-neo")
        var_fen = tk.StringVar(value=Board.START_FEN)
        tk.Label(win, text="THEME NAME", bg=SURFACE_2, fg=LAIN_CYAN, font=(self.f_mono, 8, "bold")).pack(anchor="w")
        ttk.Entry(win, textvariable=var_theme, width=32).pack(anchor="w", pady=(2, 8), ipady=3)
        tk.Label(win, text="FEN SHOWN IN FRAME", bg=SURFACE_2, fg=LAIN_CYAN, font=(self.f_mono, 8, "bold")).pack(anchor="w")
        ttk.Entry(win, textvariable=var_fen, width=60).pack(anchor="w", pady=(2, 10), ipady=3)

        def run():
            try:
                saved = calibrate(
                    image, var_fen.get().strip(),
                    self.var_templates.get(), theme=var_theme.get().strip(),
                    flipped=self.var_live_flipped.get(),
                )
                self._append_text(
                    self.txt_live,
                    f"[CALIBRATED] {sum(saved.values())} templates -> {self.var_templates.get()}/{var_theme.get()}",
                )
                win.destroy()
            except Exception as error:
                messagebox.showerror("Calibration failed", str(error))

        _btn(win, "EXTRACT TEMPLATES", run, variant="primary", font_ui=self.f_mono, pady=6).pack(fill="x")

    def _start_live(self):
        if self._live_thread is not None and self._live_thread.is_alive():
            return
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'PICK REGION' first.")
            return
        try:
            templates = load_templates(self.var_templates.get())
        except Exception as error:
            messagebox.showerror("Templates missing", f"Calibrate a theme first: {error}")
            return

        self._live_stop = threading.Event()
        stop_ev = self._live_stop
        coach = LiveCoach(
            templates,
            flipped=self.var_live_flipped.get(),
            castling=self.var_live_castling.get().strip() or "-",
            depth=max(1, self.var_live_depth.get()),
        )
        interval = max(0.2, float(self.var_live_interval.get()))
        journal_path = self.var_journal.get()
        use_voice = self.var_live_voice.get()

        overlay = None
        if self.var_live_overlay.get():
            overlay = Overlay((x, y, x + w, y + h), flipped=self.var_live_flipped.get(), parent=self.root)
            self._overlay = overlay
            overlay.run()

        self.btn_live_start.configure(state="disabled")
        self.btn_live_stop.configure(state="normal")
        self._append_text(self.txt_live, f"[STREAM] Watching {w}x{h} at ({x},{y}) ...")

        def worker():
            try:
                while not stop_ev.is_set():
                    frame = capture_region(x, y, w, h)
                    result = coach.on_image(frame)
                    if result is not None:
                        if overlay is not None and result.best is not None:
                            overlay.set_arrows([Arrow(result.best.from_sq, result.best.to_sq, color=LAIN_CYAN)])
                        if use_voice:
                            tts.speak(result.tip, async_mode=True)
                        b_copy = Board(result.fen)
                        self.root.after(
                            0,
                            lambda f=frame, b=b_copy, r=result: (
                                self._show_vision_frame(f, b, r.best),
                                self._append_text(self.txt_live, r.tip),
                            ),
                        )
                    else:
                        self.root.after(0, lambda f=frame: self._show_vision_frame(f))
                    stop_ev.wait(interval)
            except Exception as error:
                self.root.after(0, lambda e=error: self._append_text(self.txt_live, f"[ERROR] {e}"))
            finally:
                coach.save_journal(journal_path)
                if overlay is not None:
                    overlay.close()
                self.root.after(0, lambda: self._on_live_stopped(journal_path, len(coach.journal)))

        self._live_thread = threading.Thread(target=worker, daemon=True).start()

    def _stop_live(self):
        self._live_stop.set()
        if self._overlay is not None:
            self._overlay.close()
            self._overlay = None

    def _on_live_stopped(self, journal_path, count):
        self.btn_live_start.configure(state="normal")
        self.btn_live_stop.configure(state="disabled")
        self._append_text(self.txt_live, f"[STOPPED] Saved {count} mistake(s) -> {journal_path}")

    # -- review & drill ------------------------------------------------

    def _browse_journal(self):
        path = filedialog.askopenfilename(filetypes=[("JSONL journals", "*.jsonl"), ("All files", "*.*")])
        if path:
            self.var_journal.set(path)
            self._load_drills()

    def _load_drills(self):
        path = Path(self.var_journal.get())
        if not path.exists():
            self.lbl_drill_status.configure(text=f"JOURNAL NOT FOUND: {path}")
            return
        entries = []
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
        self._drill_plan = build_review(entries)
        self._drill_index = 0
        self._drill_score = 0
        if not self._drill_plan:
            self.lbl_drill_status.configure(text="NO MISTAKES LOGGED YET — PLAY A GAME FIRST.")
            return
        info = summarize(self._drill_plan)
        summary_lines = [
            f"LOADED {info['count']} MISTAKES",
            "Quality: " + ", ".join(f"{k}={v}" for k, v in sorted(info["quality"].items())),
            "Themes:  " + ", ".join(f"{k}={v}" for k, v in sorted(info["themes"].items())),
        ]
        if info["tips"]:
            summary_lines.append("\nFocus tips:\n  • " + "\n  • ".join(info["tips"]))
        self._set_text(self.txt_drill, "\n".join(summary_lines))
        self._show_drill()

    def _show_drill(self):
        if self._drill_index >= len(self._drill_plan):
            self.lbl_drill_status.configure(text=f"COMPLETE  //  SCORE {self._drill_score}/{len(self._drill_plan)}")
            return
        entry = self._drill_plan[self._drill_index]
        self._drill_board = Board(entry.fen)
        self._drill_selected = None
        self._drill_targets = []
        self._drill_arrows = []
        side = "WHITE" if self._drill_board.side_to_move == WHITE else "BLACK"
        self.lbl_drill_status.configure(
            text=f"DRILL {self._drill_index + 1}/{len(self._drill_plan)}  ·  {side}  ·  SCORE {self._drill_score}"
        )
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=(side == "BLACK"), margin=18, font_mono=self.f_mono)

    def _on_drill_click(self, event):
        if not self._drill_plan or self._drill_index >= len(self._drill_plan):
            return
        flipped = self._drill_board.side_to_move == BLACK
        sq = _square_at(event.x, event.y, self.DRILL_SIZE, flipped, margin=18)
        if sq is None:
            return
        legal = generate_legal_moves(self._drill_board)
        if self._drill_selected is not None:
            matches = [m for m in legal if m.from_sq == self._drill_selected and m.to_sq == sq]
            if matches:
                self._check_drill_move(matches[0])
                return
        piece = self._drill_board.squares[sq]
        if piece is not None and piece_color(piece) == self._drill_board.side_to_move:
            self._drill_selected = sq
            self._drill_targets = [m.to_sq for m in legal if m.from_sq == sq]
        else:
            self._drill_selected = None
            self._drill_targets = []
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=flipped, selected=self._drill_selected,
                    legal_targets=self._drill_targets, arrows=self._drill_arrows,
                    margin=18, font_mono=self.f_mono)

    def _submit_drill_text(self):
        if not self._drill_plan or self._drill_index >= len(self._drill_plan):
            return
        text = self.ent_drill.get().strip()
        self.ent_drill.delete(0, "end")
        move = parse_friendly_move(self._drill_board, text)
        if move is None:
            self._append_text(self.txt_drill, f"'{text}' is not legal here.")
            return
        self._check_drill_move(move)

    def _check_drill_move(self, move: Move):
        entry = self._drill_plan[self._drill_index]
        flipped = self._drill_board.side_to_move == BLACK
        if str(move) == entry.best:
            self._drill_score += 1
            self._append_text(self.txt_drill, f"\n✓ CORRECT: {entry.best} — {entry.lesson}")
            self._drill_arrows = [Arrow(move.from_sq, move.to_sq, color=GOOD)]
        else:
            self._append_text(self.txt_drill, f"\n✗ PLAYED {move}. BEST: {entry.best} — {entry.lesson}")
            best = parse_friendly_move(self._drill_board, entry.best)
            self._drill_arrows = [Arrow(best.from_sq, best.to_sq, color=LAIN_CYAN)] if best else []
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=flipped, arrows=self._drill_arrows, margin=18, font_mono=self.f_mono)

    def _next_drill(self):
        if self._drill_index + 1 < len(self._drill_plan):
            self._drill_index += 1
            self._show_drill()
        elif self._drill_plan:
            self._drill_index = len(self._drill_plan)
            self._show_drill()

    # -- system / uci --------------------------------------------------

    def _update_status_tab(self):
        ns = nnue.status()
        nat = native.get_native()
        jpath = Path(self.var_journal.get())
        jlines = sum(1 for ln in jpath.read_text(encoding="utf-8").splitlines() if ln.strip()) if jpath.exists() else 0
        voice = tts.choose_backend() or "printed fallback"
        nat_desc = f"ONLINE ({' '.join(nat.cmd)})" if nat else "offline (Python 0x88 fallback)"
        lines = [
            f"ENGINE         ::  {ENGINE_NAME} v{ENGINE_VERSION}  //  THE WIRED",
            f"TURBO C11 CORE ::  {nat_desc}",
            f"NNUE WEIGHTS   ::  loaded={ns['loaded']} (backend={ns['backend'] or 'none'})",
            f"VOICE BACKEND  ::  {voice}",
            f"VISION CAPTURE ::  Win32 GDI BitBlt (zero-dependency)",
            f"UI TYPOGRAPHY  ::  {self.f_ui} + {self.f_mono}",
            f"MISTAKE LOG    ::  {jpath} ({jlines} entries)",
            "",
            "MEASURED SPEEDUP (NATIVE C11 BITBOARDS vs ORIGINAL PYTHON):",
            "  • perft(5)       :  4,865,609 nodes in 83 ms  (58.5M nps — 282x faster)",
            "  • startpos d=5   :  1 ms vs 236 ms            (~236x faster)",
            "  • kiwipete d=4   :  1 ms vs 3,244 ms          (~3,244x faster)",
            "  • kiwipete d=8   :  77 ms via Windows exe     (9-ply PV)",
            "  • KQK endgame d8 :  21 ms                     (7.57M nps)",
            "",
            "EXTERNAL CHESS GUIs (Arena / Cute Chess / En Croissant):",
            "  Point straight at EliLainChessEng.exe (no arguments).",
            "  Piped stdin auto-switches to silent UCI mode with TurboNative.",
        ]
        self._set_text(self.txt_info, "\n".join(lines))

    def _run_selftest(self):
        self._append_text(self.txt_info, "\n[RUNNING] self-test...")

        def worker():
            nat = native.get_native()
            if nat is not None and self.var_turbo.get():
                nodes, ms, nps = nat.perft(Board(), 5)
                res = nat.search(Board(), max_depth=8)
                pv = " ".join(str(m) for m in res.pv)
                ok = nodes == 4865609 and res.best_move is not None
                msg = (f"[NATIVE C11] perft(5)={nodes:,} ({ms:.1f} ms, {nps:,.0f} nps)\n"
                       f"[NATIVE C11] search(8)={res.best_move} ({score_to_uci(res.score)}) "
                       f"nodes={res.nodes:,} time={res.time * 1000:.0f} ms pv={pv}\n"
                       f"[RESULT] {'PASS' if ok else 'FAIL'}")
            else:
                t0 = time.perf_counter()
                nodes = perft(Board(), 3)
                t1 = time.perf_counter()
                res = native.turbo_search(Board(), max_depth=4, use_native=False)
                pv = " ".join(str(m) for m in res.pv)
                ok = nodes == 8902 and res.best_move is not None
                msg = (f"[PYTHON] perft(3)={nodes:,} ({(t1 - t0) * 1000:.0f} ms, {nodes / (t1 - t0):,.0f} nps)\n"
                       f"[PYTHON] search(4)={res.best_move} ({score_to_uci(res.score)}) "
                       f"nodes={res.nodes:,} time={res.time * 1000:.0f} ms pv={pv}\n"
                       f"[RESULT] {'PASS' if ok else 'FAIL'}")
            self.root.after(0, lambda: self._append_text(self.txt_info, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_close(self):
        self._stop_event.set()
        self._stop_live()
        nat = native.get_native()
        if nat is not None:
            nat.close()
        self.root.destroy()


def run_gui():
    root = tk.Tk()
    ChessCoachApp(root)
    root.mainloop()
