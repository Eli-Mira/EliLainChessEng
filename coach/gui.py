"""Interactive desktop GUI for EliLainChessEng (pure tkinter, zero extra deps).

Connects every module into one Sakura-dark desktop app:
- Play & Coach: play vs EliLainChessEng (Elo 500-2800), free analysis,
  endgame trainer presets, live eval bar, hint arrows, mistake explanations
  (for both player and Elo-limited engine mistakes), NNUE toggle, TTS voice,
  FEN/PGN helpers, and automatic mistake journaling.
- Review & Drill: summarize live_journal.jsonl and drill missed positions
  directly on an interactive board.
- Live Screen Coach: visual drag-to-select board region picker, theme
  calibration, click-through arrow overlay, and continuous capture loop.
- Engine / UCI: live status, self-test, and GUI integration instructions.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from engine import nnue
from engine.board import Board
from engine.core import (
    BLACK, WHITE, Move, file_of, make_square, piece_color, rank_of, square_name,
)
from engine.movegen import generate_legal_moves
from engine.perft import perft
from engine.search import MATE_THRESHOLD, score_to_uci, search
from engine.strength import MAX_ELO, MIN_ELO, from_elo
from engine.tt import TranspositionTable
from engine.uci import ENGINE_NAME, ENGINE_VERSION

from .live import BLUNDER_THRESHOLD, MISTAKE_THRESHOLD, LiveCoach
from .overlay.overlay import Arrow, Overlay, select_region
from .review import (
    build_review, explain_mistake, parse_friendly_move, summarize,
)
from .screen_reader.calibrate import calibrate
from .screen_reader.capture import capture_region
from .screen_reader.image import load_png
from .screen_reader.templates import load_templates
from .voice import tts

# Sakura-dark palette
BG = "#16161d"
PANEL = "#1f1f2b"
PANEL_ALT = "#262636"
BORDER = "#34344a"
FG = "#ececf4"
MUTED = "#9898b0"
ACCENT = "#f28db2"
ACCENT_DARK = "#c9628a"
GOOD = "#2ecc71"
WARN = "#f59e0b"
BAD = "#ef4444"

SQ_LIGHT = "#e8dce2"
SQ_DARK = "#7d6875"
SQ_LAST_LIGHT = "#f5d79b"
SQ_LAST_DARK = "#b89552"
SQ_SEL = "#f28db2"

GLYPHS = {
    "K": "♔", "Q": "♕", "R": "♖", "B": "♗", "N": "♘", "P": "♙",
    "k": "♚", "q": "♛", "r": "♜", "b": "♝", "n": "♞", "p": "♟",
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


def _square_at(x, y, board_size, flipped):
    cell = board_size / 8
    col = int(x // cell)
    row = int(y // cell)
    if not (0 <= col < 8 and 0 <= row < 8):
        return None
    f = 7 - col if flipped else col
    r = row if flipped else 7 - row
    return make_square(f, r)


def _draw_board(canvas, board, size, flipped=False, selected=None,
                legal_targets=(), last_move=None, arrows=()):
    canvas.delete("all")
    cell = size / 8
    target_set = set(legal_targets)

    for r in range(8):
        for f in range(8):
            sq = make_square(f, r)
            col = 7 - f if flipped else f
            row = r if flipped else 7 - r
            x0, y0 = col * cell, row * cell
            x1, y1 = x0 + cell, y0 + cell
            is_light = (f + r) % 2 == 1

            if sq == selected:
                fill = SQ_SEL
            elif last_move is not None and sq in (last_move.from_sq, last_move.to_sq):
                fill = SQ_LAST_LIGHT if is_light else SQ_LAST_DARK
            else:
                fill = SQ_LIGHT if is_light else SQ_DARK

            canvas.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")

            if sq in target_set:
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if board.squares[sq] is not None:
                    canvas.create_oval(
                        x0 + 3, y0 + 3, x1 - 3, y1 - 3,
                        outline=GOOD, width=max(2, int(cell * 0.06)),
                    )
                else:
                    rad = cell * 0.14
                    canvas.create_oval(
                        cx - rad, cy - rad, cx + rad, cy + rad,
                        fill=GOOD, outline="",
                    )

            piece = board.squares[sq]
            if piece is not None:
                font_size = max(16, int(cell * 0.62))
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                fg = "#ffffff" if piece.isupper() else "#17171f"
                shadow = "#17171f" if piece.isupper() else "#dcdce6"
                canvas.create_text(
                    cx + 1, cy + 1, text=GLYPHS[piece],
                    font=("Segoe UI Symbol", font_size), fill=shadow,
                )
                canvas.create_text(
                    cx, cy, text=GLYPHS[piece],
                    font=("Segoe UI Symbol", font_size), fill=fg,
                )

            if col == 0:
                canvas.create_text(
                    x0 + 4, y0 + 3, text=str(r + 1), anchor="nw",
                    font=("Segoe UI", max(8, int(cell * 0.16))),
                    fill=SQ_DARK if is_light else SQ_LIGHT,
                )
            if row == 7:
                canvas.create_text(
                    x1 - 4, y1 - 3, text="abcdefgh"[f], anchor="se",
                    font=("Segoe UI", max(8, int(cell * 0.16))),
                    fill=SQ_DARK if is_light else SQ_LIGHT,
                )

    for arrow in arrows:
        fc = 7 - file_of(arrow.from_sq) if flipped else file_of(arrow.from_sq)
        fr = rank_of(arrow.from_sq) if flipped else 7 - rank_of(arrow.from_sq)
        tc = 7 - file_of(arrow.to_sq) if flipped else file_of(arrow.to_sq)
        tr = rank_of(arrow.to_sq) if flipped else 7 - rank_of(arrow.to_sq)
        canvas.create_line(
            (fc + 0.5) * cell, (fr + 0.5) * cell,
            (tc + 0.5) * cell, (tr + 0.5) * cell,
            arrow="last", fill=arrow.color, width=max(4, int(cell * 0.1)),
            arrowshape=(14, 18, 7),
        )


def _export_pgn(moves, start_fen, result="*"):
    """Build a minimal valid PGN string from a list of UCI moves."""
    headers = [
        '[Event "EliLainChessEng Session"]',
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


class ChessCoachApp:
    BOARD_SIZE = 512
    DRILL_SIZE = 384

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{ENGINE_NAME} {ENGINE_VERSION} — Desktop Chess Coach")
        self.root.configure(bg=BG)
        self.root.minsize(920, 620)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Shared engine state
        self.board = Board()
        self.start_fen = Board.START_FEN
        self.tt = TranspositionTable()
        self.rng = random.Random()
        self.move_history: list[str] = []
        self.last_move: Move | None = None
        self.selected_sq: int | None = None
        self.legal_targets: list[int] = []
        self.arrows: list[Arrow] = []
        self.thinking = False
        self._stop_event = threading.Event()
        self._last_eval_white = 0  # centipawns from White's POV
        self._pending_best: tuple[Move | None, int] = (None, 0)

        # Live screen coach state
        self._live_stop = threading.Event()
        self._live_thread: threading.Thread | None = None
        self._overlay: Overlay | None = None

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
        self.var_preset = tk.StringVar(value="Start Position")
        self.var_limit = tk.BooleanVar(value=True)
        self.var_elo = tk.IntVar(value=1400)
        self.var_depth = tk.IntVar(value=3)
        self.var_nnue = tk.BooleanVar(value=False)
        self.var_voice = tk.BooleanVar(value=False)
        self.var_flipped = tk.BooleanVar(value=False)
        self.var_journal = tk.StringVar(value=DEFAULT_JOURNAL)

        self.var_region = tk.StringVar(value="")
        self.var_templates = tk.StringVar(value=DEFAULT_TEMPLATES)
        self.var_live_flipped = tk.BooleanVar(value=False)
        self.var_live_castling = tk.StringVar(value="KQkq")
        self.var_live_depth = tk.IntVar(value=2)
        self.var_live_interval = tk.DoubleVar(value=1.0)
        self.var_live_overlay = tk.BooleanVar(value=True)
        self.var_live_voice = tk.BooleanVar(value=False)

        self._configure_styles()
        self._build_ui()
        self._refresh_board()
        self._update_status_tab()
        self._seed_analysis()

    # -- styling -------------------------------------------------------

    def _configure_styles(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=MUTED,
                        padding=(14, 7), font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab",
                  background=[("selected", PANEL_ALT)],
                  foreground=[("selected", ACCENT)])
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("Title.TLabel", background=PANEL, foreground=ACCENT,
                        font=("Segoe UI", 11, "bold"))
        style.configure("TCheckbutton", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("TRadiobutton", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("TButton", background=PANEL_ALT, foreground=FG,
                        font=("Segoe UI", 9), padding=(8, 4))
        style.map("TButton", background=[("active", BORDER)])
        style.configure("Accent.TButton", background=ACCENT_DARK, foreground="#ffffff",
                        font=("Segoe UI", 9, "bold"), padding=(10, 5))
        style.map("Accent.TButton", background=[("active", ACCENT)])

    # -- layout --------------------------------------------------------

    def _build_ui(self):
        header = tk.Frame(self.root, bg=PANEL, height=40)
        header.pack(fill="x")
        tk.Label(
            header, text=f"✦  {ENGINE_NAME} {ENGINE_VERSION}",
            bg=PANEL, fg=ACCENT, font=("Segoe UI", 12, "bold"),
        ).pack(side="left", padx=14, pady=7)
        self.lbl_status = tk.Label(
            header, text="Ready — click a piece to play",
            bg=PANEL, fg=MUTED, font=("Segoe UI", 9),
        )
        self.lbl_status.pack(side="right", padx=14)

        self.tabs = ttk.Notebook(self.root)
        self.tabs.pack(fill="both", expand=True, padx=10, pady=8)

        self.tab_play = ttk.Frame(self.tabs)
        self.tab_drill = ttk.Frame(self.tabs)
        self.tab_live = ttk.Frame(self.tabs)
        self.tab_info = ttk.Frame(self.tabs)

        self.tabs.add(self.tab_play, text="Play & Coach")
        self.tabs.add(self.tab_drill, text="Review & Drill")
        self.tabs.add(self.tab_live, text="Live Screen Coach")
        self.tabs.add(self.tab_info, text="Engine / UCI")

        self._build_play_tab()
        self._build_drill_tab()
        self._build_live_tab()
        self._build_info_tab()

    def _build_play_tab(self):
        left = tk.Frame(self.tab_play, bg=BG)
        left.pack(side="left", padx=(8, 6), pady=8)

        # Eval bar
        eval_wrap = tk.Frame(left, bg=BG)
        eval_wrap.pack(side="left", fill="y", padx=(0, 8))
        self.eval_bar = tk.Canvas(eval_wrap, width=22, height=self.BOARD_SIZE,
                                  bg="#1f1f2b", highlightthickness=1, highlightbackground=BORDER)
        self.eval_bar.pack()
        self.lbl_eval = tk.Label(eval_wrap, text="0.0", bg=BG, fg=FG,
                                 font=("Consolas", 9, "bold"), width=5)
        self.lbl_eval.pack(pady=(4, 0))

        # Main board canvas
        board_wrap = tk.Frame(left, bg=BG)
        board_wrap.pack(side="left")
        self.canvas = tk.Canvas(
            board_wrap, width=self.BOARD_SIZE, height=self.BOARD_SIZE,
            bg=BG, highlightthickness=2, highlightbackground=BORDER,
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_board_click)

        # Right control panel
        right = ttk.Frame(self.tab_play, style="Panel.TFrame", padding=12)
        right.pack(side="left", fill="both", expand=True, padx=(4, 8), pady=8)

        ttk.Label(right, text="Game & Coach Controls", style="Title.TLabel").pack(anchor="w")

        mode_row = ttk.Frame(right, style="Panel.TFrame")
        mode_row.pack(fill="x", pady=(8, 4))
        ttk.Label(mode_row, text="Play as:").pack(side="left", padx=(0, 6))
        for val, label in (("white", "White"), ("black", "Black"), ("analysis", "Analysis")):
            ttk.Radiobutton(mode_row, text=label, value=val, variable=self.var_mode,
                            command=self._on_mode_change).pack(side="left", padx=4)

        preset_row = ttk.Frame(right, style="Panel.TFrame")
        preset_row.pack(fill="x", pady=4)
        ttk.Label(preset_row, text="Position:").pack(side="left", padx=(0, 6))
        preset_box = ttk.Combobox(preset_row, textvariable=self.var_preset,
                                  values=list(PRESETS.keys()), state="readonly", width=22)
        preset_box.pack(side="left", fill="x", expand=True)
        preset_box.bind("<<ComboboxSelected>>", lambda _e: self.new_game(PRESETS[self.var_preset.get()]))

        # Strength slider
        strength_row = ttk.Frame(right, style="Panel.TFrame")
        strength_row.pack(fill="x", pady=(8, 2))
        ttk.Checkbutton(strength_row, text="Limit Elo:", variable=self.var_limit).pack(side="left")
        self.lbl_elo = ttk.Label(strength_row, text=str(self.var_elo.get()),
                                 font=("Consolas", 9, "bold"), foreground=ACCENT)
        self.lbl_elo.pack(side="right")

        elo_scale = tk.Scale(
            right, from_=MIN_ELO, to=MAX_ELO, orient="horizontal",
            variable=self.var_elo, showvalue=False, bg=PANEL, fg=FG,
            troughcolor=PANEL_ALT, activebackground=ACCENT, highlightthickness=0,
            command=lambda _v: self.lbl_elo.configure(text=str(self.var_elo.get())),
        )
        elo_scale.pack(fill="x", pady=(0, 6))

        opts_row = ttk.Frame(right, style="Panel.TFrame")
        opts_row.pack(fill="x", pady=2)
        ttk.Label(opts_row, text="Depth:").pack(side="left")
        tk.Spinbox(opts_row, from_=1, to=6, width=3, textvariable=self.var_depth,
                   bg=PANEL_ALT, fg=FG, buttonbackground=PANEL_ALT,
                   relief="flat").pack(side="left", padx=(4, 12))
        ttk.Checkbutton(opts_row, text="NNUE", variable=self.var_nnue,
                        command=self._toggle_nnue).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(opts_row, text="Voice", variable=self.var_voice).pack(side="left")

        btn_row1 = ttk.Frame(right, style="Panel.TFrame")
        btn_row1.pack(fill="x", pady=(10, 3))
        ttk.Button(btn_row1, text="New Game", style="Accent.TButton",
                   command=lambda: self.new_game(PRESETS[self.var_preset.get()])).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Hint", command=self._request_hint).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Undo", command=self._undo_move).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Flip", command=self._flip_board).pack(side="left", expand=True, fill="x", padx=2)

        btn_row2 = ttk.Frame(right, style="Panel.TFrame")
        btn_row2.pack(fill="x", pady=(2, 8))
        ttk.Button(btn_row2, text="Load FEN", command=self._load_fen_dialog).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row2, text="Copy FEN", command=self._copy_fen).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row2, text="Save PGN", command=self._save_pgn).pack(side="left", expand=True, fill="x", padx=2)

        ttk.Label(right, text="Coach Feedback", style="Title.TLabel").pack(anchor="w", pady=(6, 2))
        self.txt_coach = tk.Text(
            right, height=8, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Segoe UI", 9), padx=8, pady=6,
            insertbackground=ACCENT,
        )
        self.txt_coach.pack(fill="x", pady=(0, 6))
        self.txt_coach.configure(state="disabled")

        ttk.Label(right, text="Moves & PV", style="Muted.TLabel").pack(anchor="w")
        self.txt_moves = tk.Text(
            right, height=6, wrap="word", bg=PANEL_ALT, fg=MUTED,
            relief="flat", font=("Consolas", 9), padx=8, pady=5,
        )
        self.txt_moves.pack(fill="both", expand=True)
        self.txt_moves.configure(state="disabled")

    def _build_drill_tab(self):
        left = tk.Frame(self.tab_drill, bg=BG)
        left.pack(side="left", padx=12, pady=12)
        self.drill_canvas = tk.Canvas(
            left, width=self.DRILL_SIZE, height=self.DRILL_SIZE,
            bg=BG, highlightthickness=2, highlightbackground=BORDER,
        )
        self.drill_canvas.pack()
        self.drill_canvas.bind("<Button-1>", self._on_drill_click)

        right = ttk.Frame(self.tab_drill, style="Panel.TFrame", padding=12)
        right.pack(side="left", fill="both", expand=True, padx=(0, 12), pady=12)

        ttk.Label(right, text="Mistake Review & Interactive Drills", style="Title.TLabel").pack(anchor="w")

        jrow = ttk.Frame(right, style="Panel.TFrame")
        jrow.pack(fill="x", pady=(8, 4))
        ttk.Entry(jrow, textvariable=self.var_journal).pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(jrow, text="Browse", command=self._browse_journal).pack(side="left", padx=2)
        ttk.Button(jrow, text="Load", style="Accent.TButton", command=self._load_drills).pack(side="left", padx=2)

        self.lbl_drill_status = ttk.Label(right, text="Load a journal to review mistakes.", style="Muted.TLabel")
        self.lbl_drill_status.pack(anchor="w", pady=(4, 6))

        ans_row = ttk.Frame(right, style="Panel.TFrame")
        ans_row.pack(fill="x", pady=4)
        ttk.Label(ans_row, text="Move (e.g. Nf3 / e2e4):").pack(side="left")
        self.ent_drill = ttk.Entry(ans_row, width=12)
        self.ent_drill.pack(side="left", padx=6)
        self.ent_drill.bind("<Return>", lambda _e: self._submit_drill_text())
        ttk.Button(ans_row, text="Submit", command=self._submit_drill_text).pack(side="left", padx=2)
        ttk.Button(ans_row, text="Next", command=self._next_drill).pack(side="left", padx=2)

        self.txt_drill = tk.Text(
            right, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Segoe UI", 9), padx=8, pady=8,
        )
        self.txt_drill.pack(fill="both", expand=True, pady=(8, 0))
        self.txt_drill.configure(state="disabled")
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE)

    def _build_live_tab(self):
        wrap = ttk.Frame(self.tab_live, style="Panel.TFrame", padding=16)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(wrap, text="Live Screen Coach (Local / Casual / Analysis)", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            wrap,
            text="Watches a screen region, auto-detects calibrated piece themes, "
                 "draws click-through arrows, speaks tips, and journals mistakes.",
            style="Muted.TLabel", wraplength=760,
        ).pack(anchor="w", pady=(2, 10))

        grid = ttk.Frame(wrap, style="Panel.TFrame")
        grid.pack(fill="x", pady=4)

        ttk.Label(grid, text="Board region (x,y,w,h):").grid(row=0, column=0, sticky="w", pady=4)
        ttk.Entry(grid, textvariable=self.var_region, width=24).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Button(grid, text="Pick Region on Screen", style="Accent.TButton",
                   command=self._pick_region).grid(row=0, column=2, sticky="w", padx=4)

        ttk.Label(grid, text="Templates dir:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(grid, textvariable=self.var_templates, width=24).grid(row=1, column=1, sticky="w", padx=6)
        ttk.Button(grid, text="Browse", command=self._browse_templates).grid(row=1, column=2, sticky="w", padx=4)
        ttk.Button(grid, text="Calibrate Theme...", command=self._calibrate_dialog).grid(row=1, column=3, sticky="w", padx=4)

        ttk.Label(grid, text="Castling / Depth / Interval:").grid(row=2, column=0, sticky="w", pady=4)
        sub = ttk.Frame(grid, style="Panel.TFrame")
        sub.grid(row=2, column=1, columnspan=2, sticky="w", padx=6)
        ttk.Entry(sub, textvariable=self.var_live_castling, width=8).pack(side="left", padx=(0, 8))
        tk.Spinbox(sub, from_=1, to=5, width=3, textvariable=self.var_live_depth,
                   bg=PANEL_ALT, fg=FG, relief="flat").pack(side="left", padx=(0, 8))
        tk.Spinbox(sub, from_=0.2, to=5.0, increment=0.2, width=5, textvariable=self.var_live_interval,
                   bg=PANEL_ALT, fg=FG, relief="flat").pack(side="left")

        checks = ttk.Frame(wrap, style="Panel.TFrame")
        checks.pack(fill="x", pady=8)
        ttk.Checkbutton(checks, text="Click-through arrow overlay", variable=self.var_live_overlay).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(checks, text="Voice coaching (TTS)", variable=self.var_live_voice).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(checks, text="Board flipped (Black at bottom)", variable=self.var_live_flipped).pack(side="left")

        controls = ttk.Frame(wrap, style="Panel.TFrame")
        controls.pack(fill="x", pady=6)
        self.btn_live_start = ttk.Button(controls, text="Start Live Coach",
                                         style="Accent.TButton", command=self._start_live)
        self.btn_live_start.pack(side="left", padx=(0, 8))
        self.btn_live_stop = ttk.Button(controls, text="Stop", state="disabled",
                                        command=self._stop_live)
        self.btn_live_stop.pack(side="left")

        self.txt_live = tk.Text(
            wrap, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Consolas", 9), padx=8, pady=8,
        )
        self.txt_live.pack(fill="both", expand=True, pady=(10, 0))
        self.txt_live.configure(state="disabled")

    def _build_info_tab(self):
        wrap = ttk.Frame(self.tab_info, style="Panel.TFrame", padding=16)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(wrap, text=f"{ENGINE_NAME} {ENGINE_VERSION} — Engine & UCI Info",
                  style="Title.TLabel").pack(anchor="w")

        self.txt_info = tk.Text(
            wrap, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Consolas", 9), padx=10, pady=10, height=16,
        )
        self.txt_info.pack(fill="both", expand=True, pady=(8, 10))
        self.txt_info.configure(state="disabled")

        btn_row = ttk.Frame(wrap, style="Panel.TFrame")
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Run Engine Self-Test (perft 3 + search 3)",
                   style="Accent.TButton", command=self._run_selftest).pack(side="left", padx=(0, 8))
        ttk.Button(btn_row, text="Refresh Status", command=self._update_status_tab).pack(side="left")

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

    def _say(self, text):
        if self.var_voice.get():
            tts.speak(text, async_mode=True)

    def _refresh_board(self):
        _draw_board(
            self.canvas, self.board, self.BOARD_SIZE,
            flipped=self.var_flipped.get(),
            selected=self.selected_sq,
            legal_targets=self.legal_targets,
            last_move=self.last_move,
            arrows=self.arrows,
        )
        self._draw_eval_bar()
        self._refresh_moves_box()

    def _draw_eval_bar(self):
        h = self.BOARD_SIZE
        self.eval_bar.delete("all")
        cp = max(-1000, min(1000, self._last_eval_white))
        white_frac = 0.5 + (cp / 2000.0)
        white_h = int(h * white_frac)
        if self.var_flipped.get():
            self.eval_bar.create_rectangle(0, 0, 22, white_h, fill="#f2ecf0", outline="")
            self.eval_bar.create_rectangle(0, white_h, 22, h, fill="#22222e", outline="")
        else:
            self.eval_bar.create_rectangle(0, 0, 22, h - white_h, fill="#22222e", outline="")
            self.eval_bar.create_rectangle(0, h - white_h, 22, h, fill="#f2ecf0", outline="")
        if abs(self._last_eval_white) >= MATE_THRESHOLD:
            self.lbl_eval.configure(text=score_to_uci(self._last_eval_white).replace("mate ", "M"))
        else:
            self.lbl_eval.configure(text=f"{self._last_eval_white / 100:+.1f}")

    def _refresh_moves_box(self, pv_text=""):
        lines = []
        for i in range(0, len(self.move_history), 2):
            num = i // 2 + 1
            w = self.move_history[i]
            b = self.move_history[i + 1] if i + 1 < len(self.move_history) else ""
            lines.append(f"{num}. {w} {b}".rstrip())
        text = "  ".join(lines) if lines else "(no moves yet)"
        if pv_text:
            text += f"\n\nPV: {pv_text}"
        self._set_text(self.txt_moves, text)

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
        self.var_flipped.set(self.var_mode.get() == "black")
        self._set_text(self.txt_coach, "New game ready. Make your move — I'll score and explain every swing.")
        self._refresh_board()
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
                self.lbl_status.configure(text=f"NNUE loaded ({net.backend} backend)")
            except Exception as error:
                self.var_nnue.set(False)
                messagebox.showerror("NNUE Error", str(error))
        else:
            nnue.clear()
            self.lbl_status.configure(text="Handcrafted eval active")
        self._update_status_tab()

    def _flip_board(self):
        self.var_flipped.set(not self.var_flipped.get())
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
        win.configure(bg=PANEL)
        tk.Label(win, text="Paste FEN:", bg=PANEL, fg=FG).pack(anchor="w", padx=10, pady=(10, 4))
        var = tk.StringVar(value=self.board.to_fen())
        ent = ttk.Entry(win, textvariable=var, width=62)
        ent.pack(padx=10, pady=4)
        ent.focus_set()

        def apply():
            self.new_game(var.get().strip())
            win.destroy()

        ttk.Button(win, text="Load", style="Accent.TButton", command=apply).pack(pady=10)

    def _copy_fen(self):
        fen = self.board.to_fen()
        self.root.clipboard_clear()
        self.root.clipboard_append(fen)
        self.lbl_status.configure(text="FEN copied to clipboard")

    def _save_pgn(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".pgn", filetypes=[("PGN files", "*.pgn"), ("All files", "*.*")]
        )
        if not path:
            return
        Path(path).write_text(_export_pgn(self.move_history, self.start_fen), encoding="utf-8")
        self.lbl_status.configure(text=f"Saved PGN: {Path(path).name}")

    def _pick_promotion(self):
        win = tk.Toplevel(self.root)
        win.title("Promote pawn")
        win.configure(bg=PANEL)
        win.transient(self.root)
        win.grab_set()
        choice = {"p": "Q"}
        for code, name in (("Q", "Queen"), ("R", "Rook"), ("B", "Bishop"), ("N", "Knight")):
            ttk.Button(win, text=name, command=lambda c=code: (choice.__setitem__("p", c), win.destroy())).pack(
                side="left", padx=6, pady=12
            )
        self.root.wait_window(win)
        return choice["p"]

    def _on_board_click(self, event):
        if self.thinking:
            return
        if self._is_engine_turn():
            return
        sq = _square_at(event.x, event.y, self.BOARD_SIZE, self.var_flipped.get())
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
        """Quietly compute best move for the current turn so player moves can be scored."""
        if not generate_legal_moves(self.board):
            self._handle_game_over()
            return
        fen = self.board.to_fen()
        depth = max(1, min(4, self.var_depth.get()))

        def worker():
            res = search(Board(fen), max_depth=depth, tt=self.tt)
            self.root.after(0, lambda: self._on_seed_done(fen, res))

        threading.Thread(target=worker, daemon=True).start()

    def _on_seed_done(self, fen, res):
        if self.board.to_fen() != fen:
            return
        self._pending_best = (res.best_move, res.score)
        white_score = res.score if self.board.side_to_move == WHITE else -res.score
        self._last_eval_white = white_score
        self._draw_eval_bar()
        if res.pv:
            self._refresh_moves_box(" ".join(str(m) for m in res.pv))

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

        # Score the player's move in the background and show coaching feedback.
        self._score_and_reply(prev_board, prev_fen, move, prev_best, prev_score)

    def _score_and_reply(self, prev_board, prev_fen, played, prev_best, prev_score):
        if not generate_legal_moves(self.board):
            self._handle_game_over()
            return

        self.thinking = True
        self._stop_event = threading.Event()
        stop_ev = self._stop_event
        depth = max(1, min(6, self.var_depth.get()))
        limit = self.var_limit.get()
        elo = self.var_elo.get()
        engine_turn = self._is_engine_turn()
        cur_fen = self.board.to_fen()

        self.lbl_status.configure(text="Analyzing...")

        def worker():
            strength = from_elo(elo) if (engine_turn and limit) else None
            # Search once for coaching accuracy (full depth), plus strength-limited choice if needed.
            coach_res = search(Board(cur_fen), max_depth=depth, stop_event=stop_ev, tt=self.tt)
            play_res = coach_res
            if engine_turn and strength is not None:
                play_res = search(
                    Board(cur_fen), max_depth=depth, stop_event=stop_ev,
                    tt=self.tt, strength=strength, rng=self.rng, exact_root=True,
                )
            self.root.after(0, lambda: self._finish_turn(
                prev_board, prev_fen, played, prev_best, prev_score,
                coach_res, play_res, engine_turn, elo if strength else None,
            ))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_turn(self, prev_board, prev_fen, played, prev_best, prev_score,
                     coach_res, play_res, engine_turn, active_elo):
        self.thinking = False
        lines = []

        # 1. Explain the player's move.
        loss = 0
        if prev_best is not None and abs(prev_score) < MATE_THRESHOLD and abs(coach_res.score) < MATE_THRESHOLD:
            loss = max(0, prev_score + coach_res.score)
            if str(played) == str(prev_best):
                lines.append(f"✓ Good move: {played} matched the engine's top choice.")
            elif loss >= MISTAKE_THRESHOLD:
                explanation = explain_mistake(prev_board, played, prev_best, loss)
                tag = "✗ " if loss >= BLUNDER_THRESHOLD else "! "
                lines.append(tag + explanation)
                self.arrows = [Arrow(prev_best.from_sq, prev_best.to_sq, color=GOOD)]
                try:
                    _append_journal(self.var_journal.get(), {
                        "fen": prev_fen,
                        "played": str(played),
                        "best": str(prev_best),
                        "loss": loss,
                    })
                except OSError:
                    pass
                self._say(explanation)
            else:
                lines.append(f"• {played} played (eval diff {loss / 100:.1f} pawns). Engine preferred {prev_best}.")

        # 2. If engine's turn, make the move (and explain any deliberate Elo mistake!).
        if engine_turn and play_res.best_move is not None:
            best_for_engine = play_res.root_scores[0] if play_res.root_scores else (coach_res.score, coach_res.best_move)
            eng_move = play_res.best_move
            eng_board_before = Board(self.board.to_fen())
            self.board.make_move(eng_move)
            self.move_history.append(str(eng_move))
            self.last_move = eng_move

            if active_elo is not None and best_for_engine[1] is not None and str(eng_move) != str(best_for_engine[1]):
                eng_loss = max(0, best_for_engine[0] - play_res.score)
                msg = explain_mistake(eng_board_before, eng_move, best_for_engine[1], eng_loss)
                lines.append(f"🤖 Engine (Elo {active_elo}) slipped on purpose: {msg}")
            else:
                lines.append(f"🤖 Engine played {eng_move} ({score_to_uci(play_res.score)}).")

            self._pending_best = (None, 0)
            self._seed_analysis()
        else:
            self._pending_best = (coach_res.best_move, coach_res.score)
            white_score = coach_res.score if self.board.side_to_move == WHITE else -coach_res.score
            self._last_eval_white = white_score

        self._set_text(self.txt_coach, "\n\n".join(lines) or f"Moved {played}.")
        self._refresh_board()
        if coach_res.pv:
            self._refresh_moves_box(" ".join(str(m) for m in coach_res.pv))

        if not generate_legal_moves(self.board):
            self._handle_game_over()
        else:
            side = "White" if self.board.side_to_move == WHITE else "Black"
            self.lbl_status.configure(text=f"{side} to move")

    def _start_engine_move(self):
        if self.thinking:
            return
        self.thinking = True
        self._stop_event = threading.Event()
        depth = max(1, min(6, self.var_depth.get()))
        strength = from_elo(self.var_elo.get()) if self.var_limit.get() else None
        fen = self.board.to_fen()
        self.lbl_status.configure(text="Engine thinking...")

        def worker():
            res = search(Board(fen), max_depth=depth, stop_event=self._stop_event,
                         tt=self.tt, strength=strength, rng=self.rng, exact_root=strength is not None)
            self.root.after(0, lambda: self._on_engine_move(fen, res, strength))

        threading.Thread(target=worker, daemon=True).start()

    def _on_engine_move(self, fen, res, strength):
        self.thinking = False
        if self.board.to_fen() != fen or res.best_move is None:
            return
        self.board.make_move(res.best_move)
        self.move_history.append(str(res.best_move))
        self.last_move = res.best_move
        self._set_text(self.txt_coach, f"🤖 Engine played {res.best_move} ({score_to_uci(res.score)}).")
        self._refresh_board()
        self._seed_analysis()
        side = "White" if self.board.side_to_move == WHITE else "Black"
        self.lbl_status.configure(text=f"{side} to move")

    def _request_hint(self):
        if self.thinking or not generate_legal_moves(self.board):
            return
        depth = max(1, min(6, self.var_depth.get()))
        fen = self.board.to_fen()
        self.lbl_status.configure(text="Finding best move...")

        def worker():
            res = search(Board(fen), max_depth=depth, tt=self.tt)
            self.root.after(0, lambda: self._show_hint(fen, res))

        threading.Thread(target=worker, daemon=True).start()

    def _show_hint(self, fen, res):
        if self.board.to_fen() != fen or res.best_move is None:
            return
        self.arrows = [Arrow(res.best_move.from_sq, res.best_move.to_sq, color=GOOD)]
        pv = " ".join(str(m) for m in res.pv) if res.pv else str(res.best_move)
        msg = f"Hint: {res.best_move} ({score_to_uci(res.score)})\nLine: {pv}"
        self._set_text(self.txt_coach, msg)
        self._refresh_board()
        self._refresh_moves_box(pv)
        self._say(f"Try {res.best_move}")
        self.lbl_status.configure(text=f"Hint: {res.best_move}")

    def _handle_game_over(self):
        if self.board.in_check(self.board.side_to_move):
            winner = "Black" if self.board.side_to_move == WHITE else "White"
            msg = f"Checkmate! {winner} wins."
        else:
            msg = "Stalemate — draw."
        self.lbl_status.configure(text=msg)
        self._append_text(self.txt_coach, "\n" + msg)
        self._say(msg)

    # -- review & drill ------------------------------------------------

    def _browse_journal(self):
        path = filedialog.askopenfilename(filetypes=[("JSONL journals", "*.jsonl"), ("All files", "*.*")])
        if path:
            self.var_journal.set(path)
            self._load_drills()

    def _load_drills(self):
        path = Path(self.var_journal.get())
        if not path.exists():
            self.lbl_drill_status.configure(text=f"Journal not found: {path}")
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
            self.lbl_drill_status.configure(text="No mistakes recorded yet — play a game first!")
            self._set_text(self.txt_drill, "Play a game in 'Play & Coach' or run 'Live Screen Coach' to build your mistake journal.")
            return
        info = summarize(self._drill_plan)
        summary_lines = [
            f"Loaded {info['count']} mistakes.",
            "Quality: " + ", ".join(f"{k}={v}" for k, v in sorted(info["quality"].items())),
            "Themes:  " + ", ".join(f"{k}={v}" for k, v in sorted(info["themes"].items())),
        ]
        if info["tips"]:
            summary_lines.append("\nFocus tips:\n  • " + "\n  • ".join(info["tips"]))
        self._set_text(self.txt_drill, "\n".join(summary_lines))
        self._show_drill()

    def _show_drill(self):
        if self._drill_index >= len(self._drill_plan):
            self.lbl_drill_status.configure(text=f"Done! Score: {self._drill_score}/{len(self._drill_plan)}")
            return
        entry = self._drill_plan[self._drill_index]
        self._drill_board = Board(entry.fen)
        self._drill_selected = None
        self._drill_targets = []
        self._drill_arrows = []
        side = "White" if self._drill_board.side_to_move == WHITE else "Black"
        self.lbl_drill_status.configure(
            text=f"Drill {self._drill_index + 1}/{len(self._drill_plan)}  ({side} to move)  |  Score: {self._drill_score}"
        )
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=(side == "Black"))

    def _on_drill_click(self, event):
        if not self._drill_plan or self._drill_index >= len(self._drill_plan):
            return
        entry = self._drill_plan[self._drill_index]
        flipped = self._drill_board.side_to_move == BLACK
        sq = _square_at(event.x, event.y, self.DRILL_SIZE, flipped)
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
                    legal_targets=self._drill_targets, arrows=self._drill_arrows)

    def _submit_drill_text(self):
        if not self._drill_plan or self._drill_index >= len(self._drill_plan):
            return
        text = self.ent_drill.get().strip()
        self.ent_drill.delete(0, "end")
        move = parse_friendly_move(self._drill_board, text)
        if move is None:
            self._append_text(self.txt_drill, f"'{text}' is not a legal move here.")
            return
        self._check_drill_move(move)

    def _check_drill_move(self, move: Move):
        entry = self._drill_plan[self._drill_index]
        flipped = self._drill_board.side_to_move == BLACK
        if str(move) == entry.best:
            self._drill_score += 1
            self._append_text(self.txt_drill, f"\n✓ Correct! {entry.best} — {entry.lesson}")
            self._drill_arrows = [Arrow(move.from_sq, move.to_sq, color=GOOD)]
        else:
            self._append_text(self.txt_drill, f"\n✗ You played {move}. Best was {entry.best}: {entry.lesson}")
            best = parse_friendly_move(self._drill_board, entry.best)
            self._drill_arrows = [Arrow(best.from_sq, best.to_sq, color=GOOD)] if best else []
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=flipped, arrows=self._drill_arrows)
        self.lbl_drill_status.configure(
            text=f"Drill {self._drill_index + 1}/{len(self._drill_plan)}  |  Score: {self._drill_score}"
        )

    def _next_drill(self):
        if self._drill_index + 1 < len(self._drill_plan):
            self._drill_index += 1
            self._show_drill()
        elif self._drill_plan:
            self._drill_index = len(self._drill_plan)
            self._show_drill()

    # -- live screen coach ---------------------------------------------

    def _pick_region(self):
        self.root.withdraw()
        try:
            region = select_region()
        finally:
            self.root.deiconify()
        if region is not None:
            x, y, w, h = region
            self.var_region.set(f"{x},{y},{w},{h}")
            self._append_text(self.txt_live, f"Selected region: {x},{y},{w},{h}")

    def _browse_templates(self):
        path = filedialog.askdirectory()
        if path:
            self.var_templates.set(path)

    def _calibrate_dialog(self):
        img_path = filedialog.askopenfilename(
            title="Select a PNG screenshot of a known board position",
            filetypes=[("PNG images", "*.png")],
        )
        if not img_path:
            return
        win = tk.Toplevel(self.root)
        win.title("Calibrate Piece Theme")
        win.configure(bg=PANEL)
        var_theme = tk.StringVar(value="custom")
        var_fen = tk.StringVar(value=Board.START_FEN)
        ttk.Label(win, text="Theme name:").pack(anchor="w", padx=10, pady=(10, 2))
        ttk.Entry(win, textvariable=var_theme, width=30).pack(anchor="w", padx=10)
        ttk.Label(win, text="FEN shown in screenshot:").pack(anchor="w", padx=10, pady=(8, 2))
        ttk.Entry(win, textvariable=var_fen, width=60).pack(anchor="w", padx=10)

        def run():
            try:
                saved = calibrate(
                    load_png(img_path), var_fen.get().strip(),
                    self.var_templates.get(), theme=var_theme.get().strip(),
                    flipped=self.var_live_flipped.get(),
                )
                self._append_text(self.txt_live, f"Calibrated {sum(saved.values())} templates -> {self.var_templates.get()}/{var_theme.get()}")
                win.destroy()
            except Exception as error:
                messagebox.showerror("Calibration failed", str(error))

        ttk.Button(win, text="Extract Templates", style="Accent.TButton", command=run).pack(pady=10)

    def _start_live(self):
        if self._live_thread is not None and self._live_thread.is_alive():
            return
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'Pick Region on Screen' or enter x,y,w,h.")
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
            depth=self.var_live_depth.get(),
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
        self._append_text(self.txt_live, f"Watching {w}x{h} at ({x},{y}) ...")

        def worker():
            try:
                while not stop_ev.is_set():
                    frame = capture_region(x, y, w, h)
                    result = coach.on_image(frame)
                    if result is not None:
                        if overlay is not None and result.best is not None:
                            overlay.set_arrows([Arrow(result.best.from_sq, result.best.to_sq, color=GOOD)])
                        if use_voice:
                            tts.speak(result.tip, async_mode=True)
                        self.root.after(0, lambda r=result: self._append_text(self.txt_live, r.tip))
                    stop_ev.wait(interval)
            except Exception as error:
                self.root.after(0, lambda e=error: self._append_text(self.txt_live, f"ERROR: {e}"))
            finally:
                coach.save_journal(journal_path)
                if overlay is not None:
                    overlay.close()
                self.root.after(0, lambda: self._on_live_stopped(journal_path, len(coach.journal)))

        self._live_thread = threading.Thread(target=worker, daemon=True)
        self._live_thread.start()

    def _stop_live(self):
        self._live_stop.set()
        if self._overlay is not None:
            self._overlay.close()
            self._overlay = None

    def _on_live_stopped(self, journal_path, count):
        self.btn_live_start.configure(state="normal")
        self.btn_live_stop.configure(state="disabled")
        self._append_text(self.txt_live, f"Stopped. Saved {count} mistake(s) -> {journal_path}")

    # -- info tab ------------------------------------------------------

    def _update_status_tab(self):
        ns = nnue.status()
        jpath = Path(self.var_journal.get())
        jlines = 0
        if jpath.exists():
            jlines = sum(1 for ln in jpath.read_text(encoding="utf-8").splitlines() if ln.strip())
        voice = tts.choose_backend() or "printed fallback"
        lines = [
            f"Engine:          {ENGINE_NAME} {ENGINE_VERSION}",
            f"NNUE loaded:     {ns['loaded']} (backend={ns['backend'] or 'none'}, path={ns['path'] or '-'})",
            f"Built-in net:    {nnue.resolve_resource(DEFAULT_NNUE)} (exists={nnue.resolve_resource(DEFAULT_NNUE).exists()})",
            f"Voice backend:   {voice}",
            f"Mistake journal: {jpath} ({jlines} entries)",
            "",
            "Engine Features:",
            "  • 0x88 mailbox board + legal move generator (perft-verified)",
            "  • Negamax PVS, quiescence, Zobrist TT, killers, history, NMP, LMR",
            "  • Full multi-move PV extraction & UTF-8 BOM-safe UCI loop",
            "  • Elo-based strength limiting (UCI_LimitStrength / UCI_Elo 500-2800)",
            "  • Built-in fork / hanging-piece mistake explainer",
            "  • Pure-stdlib screen reader, multi-theme calibration & click-through overlay",
            "",
            "Using with external Chess GUIs (Arena / Cute Chess / En Croissant):",
            "  Point the GUI straight at EliLainChessEng.exe (no arguments).",
            "  When stdin is piped by a GUI, it automatically runs silent UCI mode!",
            "  Double-clicking the exe opens this Desktop Coach UI instead.",
        ]
        self._set_text(self.txt_info, "\n".join(lines))

    def _run_selftest(self):
        self._append_text(self.txt_info, "\nRunning self-test...")

        def worker():
            t0 = time.perf_counter()
            nodes = perft(Board(), 3)
            t1 = time.perf_counter()
            res = search(Board(), max_depth=3)
            ok = (nodes == 8902 and res.best_move is not None)
            pv = " ".join(str(m) for m in res.pv)
            msg = (f"perft(3) = {nodes} (expected 8902) in {(t1 - t0) * 1000:.0f} ms\n"
                   f"search(3) = {res.best_move} ({score_to_uci(res.score)}) "
                   f"nodes={res.nodes} pv={pv}\n"
                   f"RESULT: {'PASS' if ok else 'FAIL'}")
            self.root.after(0, lambda: self._append_text(self.txt_info, msg))

        threading.Thread(target=worker, daemon=True).start()

    def _on_close(self):
        self._stop_event.set()
        self._stop_live()
        self.root.destroy()


def run_gui():
    root = tk.Tk()
    ChessCoachApp(root)
    root.mainloop()
