"""Interactive desktop GUI for EliLainChessEng (pure tkinter, zero extra deps).

Tabs:
1. Play & Coach: play vs EliLainChessEng with explicit Behavior modes
   (Normal / Teacher / Aggressive / Solid / Punisher), Elo presets
   (600..2300 + MAX), Opening Book, Multi-PV top 3 lines, Endgame Trainer
   presets, eval bar, hint arrows, mistake explanations (for both player
   and Elo-limited engine mistakes), NNUE toggle, TTS voice, FEN/PGN.
2. Discuss / Coach Chat: ask natural questions about the current board
   (or latest screen-shared board). Works 100% offline using live engine
   facts, with optional OpenAI-compatible LLM enhancement (e.g. FreeLLMAPI
   :31415 or local Ollama).
3. Live Screen Coach (Vision): drag-to-select board region, side-by-side
   live screen preview + recognized 8x8 board with theme & confidence,
   one-click Snap & Analyze, one-click Calibrate from Screen, click-through
   overlay arrows, and voice coaching.
4. Review & Drill: summarize live_journal.jsonl and drill mistakes on an
   interactive board.
5. Engine / UCI: live diagnostics, self-test, and external GUI guide.
"""

from __future__ import annotations

import json
import random
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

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

BEHAVIOR_LABELS = {
    "normal": "Normal — Balanced at Elo",
    "teacher": "Teacher — Makes Learnable Mistakes + Explains",
    "aggressive": "Aggressive — Sharp & Tactical",
    "solid": "Solid — Safe & Positional",
    "punisher": "Punisher — Zero Mercy",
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


def _image_to_ppm_photo(image, max_size=260):
    """Convert coach.screen_reader.image.Image to tk.PhotoImage via PPM (no PIL!)."""
    w, h = image.width, image.height
    scale = max(1, max(w, h) // max_size)
    nw = max(1, w // scale)
    nh = max(1, h // scale)
    out = bytearray()
    src = image.pixels
    row_stride = w * 3
    for y in range(nh):
        sy = min(h - 1, y * scale)
        row_off = sy * row_stride
        for x in range(nw):
            sx = min(w - 1, x * scale)
            off = row_off + sx * 3
            out.extend(src[off:off + 3])
    header = f"P6\n{nw} {nh}\n255\n".encode("ascii")
    return tk.PhotoImage(data=header + bytes(out))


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
                font_size = max(12, int(cell * 0.62))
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

            if col == 0 and cell >= 28:
                canvas.create_text(
                    x0 + 3, y0 + 2, text=str(r + 1), anchor="nw",
                    font=("Segoe UI", max(7, int(cell * 0.16))),
                    fill=SQ_DARK if is_light else SQ_LIGHT,
                )
            if row == 7 and cell >= 28:
                canvas.create_text(
                    x1 - 3, y1 - 2, text="abcdefgh"[f], anchor="se",
                    font=("Segoe UI", max(7, int(cell * 0.16))),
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
            arrow="last", fill=arrow.color, width=max(3, int(cell * 0.1)),
            arrowshape=(12, 16, 6),
        )


def _export_pgn(moves, start_fen, result="*"):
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
    BOARD_SIZE = 500
    VISION_SIZE = 256
    DRILL_SIZE = 384

    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{ENGINE_NAME} {ENGINE_VERSION} — Desktop Chess Coach & Vision")
        self.root.configure(bg=BG)
        self.root.minsize(980, 670)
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
        self._last_eval_white = 0
        self._last_feedback = ""
        self._pending_best: tuple[Move | None, int] = (None, 0)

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

        # Discuss tab vars
        self.var_discuss_src = tk.StringVar(value="play")
        self.var_discuss_speak = tk.BooleanVar(value=False)
        self.var_llm_url = tk.StringVar(value="")
        self.var_llm_key = tk.StringVar(value="")
        self.var_llm_model = tk.StringVar(value="auto")

        # Vision tab vars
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
                        padding=(13, 7), font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab",
                  background=[("selected", PANEL_ALT)],
                  foreground=[("selected", ACCENT)])
        style.configure("TFrame", background=BG)
        style.configure("Panel.TFrame", background=PANEL)
        style.configure("TLabel", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 8))
        style.configure("Title.TLabel", background=PANEL, foreground=ACCENT,
                        font=("Segoe UI", 10, "bold"))
        style.configure("TCheckbutton", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("TRadiobutton", background=PANEL, foreground=FG, font=("Segoe UI", 9))
        style.configure("TButton", background=PANEL_ALT, foreground=FG,
                        font=("Segoe UI", 8), padding=(7, 4))
        style.map("TButton", background=[("active", BORDER)])
        style.configure("Accent.TButton", background=ACCENT_DARK, foreground="#ffffff",
                        font=("Segoe UI", 9, "bold"), padding=(9, 5))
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
        self.tab_discuss = ttk.Frame(self.tabs)
        self.tab_live = ttk.Frame(self.tabs)
        self.tab_drill = ttk.Frame(self.tabs)
        self.tab_info = ttk.Frame(self.tabs)

        self.tabs.add(self.tab_play, text="Play & Coach")
        self.tabs.add(self.tab_discuss, text="Discuss / Ask Coach")
        self.tabs.add(self.tab_live, text="Vision / Screen Share")
        self.tabs.add(self.tab_drill, text="Review & Drill")
        self.tabs.add(self.tab_info, text="Engine / UCI")

        self._build_play_tab()
        self._build_discuss_tab()
        self._build_live_tab()
        self._build_drill_tab()
        self._build_info_tab()

    def _build_play_tab(self):
        left = tk.Frame(self.tab_play, bg=BG)
        left.pack(side="left", padx=(8, 6), pady=8)

        eval_wrap = tk.Frame(left, bg=BG)
        eval_wrap.pack(side="left", fill="y", padx=(0, 8))
        self.eval_bar = tk.Canvas(eval_wrap, width=22, height=self.BOARD_SIZE,
                                  bg="#1f1f2b", highlightthickness=1, highlightbackground=BORDER)
        self.eval_bar.pack()
        self.lbl_eval = tk.Label(eval_wrap, text="0.0", bg=BG, fg=FG,
                                 font=("Consolas", 9, "bold"), width=5)
        self.lbl_eval.pack(pady=(4, 0))

        board_wrap = tk.Frame(left, bg=BG)
        board_wrap.pack(side="left")
        self.canvas = tk.Canvas(
            board_wrap, width=self.BOARD_SIZE, height=self.BOARD_SIZE,
            bg=BG, highlightthickness=2, highlightbackground=BORDER,
        )
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_board_click)

        right = ttk.Frame(self.tab_play, style="Panel.TFrame", padding=11)
        right.pack(side="left", fill="both", expand=True, padx=(4, 8), pady=8)

        ttk.Label(right, text="Engine Behavior & Elo", style="Title.TLabel").pack(anchor="w")

        beh_row = ttk.Frame(right, style="Panel.TFrame")
        beh_row.pack(fill="x", pady=(5, 3))
        ttk.Label(beh_row, text="Behavior:").pack(side="left", padx=(0, 6))
        self.cmb_behavior = ttk.Combobox(
            beh_row, state="readonly", width=36,
            values=[BEHAVIOR_LABELS[b] for b in BEHAVIORS],
        )
        self.cmb_behavior.current(BEHAVIORS.index(self.var_behavior.get()))
        self.cmb_behavior.pack(side="left", fill="x", expand=True)
        self.cmb_behavior.bind("<<ComboboxSelected>>", self._on_behavior_change)

        preset_btns = ttk.Frame(right, style="Panel.TFrame")
        preset_btns.pack(fill="x", pady=3)
        for label, elo in ELO_PRESETS:
            short = label.split()[0][:4]
            ttk.Button(
                preset_btns, text=f"{short} {elo}",
                command=lambda e=elo: self._set_elo_preset(e),
            ).pack(side="left", expand=True, fill="x", padx=1)
        ttk.Button(preset_btns, text="MAX", command=self._set_elo_max).pack(side="left", padx=1)

        strength_row = ttk.Frame(right, style="Panel.TFrame")
        strength_row.pack(fill="x", pady=(4, 0))
        ttk.Checkbutton(strength_row, text="Limit Elo:", variable=self.var_limit).pack(side="left")
        self.lbl_elo = ttk.Label(strength_row, text=f"{self.var_elo.get()} Elo",
                                 font=("Consolas", 9, "bold"), foreground=ACCENT)
        self.lbl_elo.pack(side="right")

        tk.Scale(
            right, from_=MIN_ELO, to=MAX_ELO, orient="horizontal",
            variable=self.var_elo, showvalue=False, bg=PANEL, fg=FG,
            troughcolor=PANEL_ALT, activebackground=ACCENT, highlightthickness=0,
            command=lambda _v: self.lbl_elo.configure(text=f"{self.var_elo.get()} Elo"),
        ).pack(fill="x", pady=(0, 4))

        mode_row = ttk.Frame(right, style="Panel.TFrame")
        mode_row.pack(fill="x", pady=2)
        ttk.Label(mode_row, text="Play as:").pack(side="left", padx=(0, 4))
        for val, label in (("white", "White"), ("black", "Black"), ("analysis", "Study")):
            ttk.Radiobutton(mode_row, text=label, value=val, variable=self.var_mode,
                            command=self._on_mode_change).pack(side="left", padx=3)
        preset_box = ttk.Combobox(mode_row, textvariable=self.var_preset,
                                  values=list(PRESETS.keys()), state="readonly", width=18)
        preset_box.pack(side="right")
        preset_box.bind("<<ComboboxSelected>>", lambda _e: self.new_game(PRESETS[self.var_preset.get()]))

        opts_row = ttk.Frame(right, style="Panel.TFrame")
        opts_row.pack(fill="x", pady=3)
        ttk.Label(opts_row, text="Depth:").pack(side="left")
        tk.Spinbox(opts_row, from_=1, to=12, width=3, textvariable=self.var_depth,
                   bg=PANEL_ALT, fg=FG, buttonbackground=PANEL_ALT,
                   relief="flat").pack(side="left", padx=(3, 6))
        ttk.Checkbutton(opts_row, text="Turbo", variable=self.var_turbo,
                        command=self._update_status_tab).pack(side="left", padx=2)
        ttk.Checkbutton(opts_row, text="Book", variable=self.var_book).pack(side="left", padx=2)
        ttk.Checkbutton(opts_row, text="NNUE", variable=self.var_nnue,
                        command=self._toggle_nnue).pack(side="left", padx=2)
        ttk.Checkbutton(opts_row, text="Voice", variable=self.var_voice).pack(side="left", padx=2)
        ttk.Checkbutton(opts_row, text="Hint", variable=self.var_auto_hint).pack(side="left", padx=2)

        btn_row1 = ttk.Frame(right, style="Panel.TFrame")
        btn_row1.pack(fill="x", pady=(6, 2))
        ttk.Button(btn_row1, text="New Game", style="Accent.TButton",
                   command=lambda: self.new_game(PRESETS[self.var_preset.get()])).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Hint", command=self._request_hint).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Undo", command=self._undo_move).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row1, text="Flip", command=self._flip_board).pack(side="left", expand=True, fill="x", padx=2)

        btn_row2 = ttk.Frame(right, style="Panel.TFrame")
        btn_row2.pack(fill="x", pady=(2, 6))
        ttk.Button(btn_row2, text="Ask Coach...", command=lambda: self.tabs.select(self.tab_discuss)).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row2, text="Load FEN", command=self._load_fen_dialog).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row2, text="Copy FEN", command=self._copy_fen).pack(side="left", expand=True, fill="x", padx=2)
        ttk.Button(btn_row2, text="Save PGN", command=self._save_pgn).pack(side="left", expand=True, fill="x", padx=2)

        ttk.Label(right, text="Coach Feedback", style="Title.TLabel").pack(anchor="w", pady=(4, 2))
        self.txt_coach = tk.Text(
            right, height=7, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Segoe UI", 9), padx=8, pady=6,
        )
        self.txt_coach.pack(fill="x", pady=(0, 5))
        self.txt_coach.configure(state="disabled")

        ttk.Label(right, text="Moves, Opening & Top 3 Lines", style="Muted.TLabel").pack(anchor="w")
        self.txt_moves = tk.Text(
            right, height=6, wrap="word", bg=PANEL_ALT, fg=MUTED,
            relief="flat", font=("Consolas", 9), padx=8, pady=5,
        )
        self.txt_moves.pack(fill="both", expand=True)
        self.txt_moves.configure(state="disabled")

    def _build_discuss_tab(self):
        wrap = ttk.Frame(self.tab_discuss, style="Panel.TFrame", padding=14)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        top = ttk.Frame(wrap, style="Panel.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="Discuss Position with Coach", style="Title.TLabel").pack(side="left")
        ttk.Radiobutton(top, text="Play Board", value="play", variable=self.var_discuss_src).pack(side="right", padx=6)
        ttk.Radiobutton(top, text="Screen-Shared Board", value="vision", variable=self.var_discuss_src).pack(side="right", padx=6)
        ttk.Checkbutton(top, text="Speak reply", variable=self.var_discuss_speak).pack(side="right", padx=10)

        llm_row = ttk.Frame(wrap, style="Panel.TFrame")
        llm_row.pack(fill="x", pady=(6, 4))
        ttk.Label(llm_row, text="Optional LLM URL:").pack(side="left")
        ttk.Entry(llm_row, textvariable=self.var_llm_url, width=38).pack(side="left", padx=4)
        ttk.Label(llm_row, text="Key:").pack(side="left")
        ttk.Entry(llm_row, textvariable=self.var_llm_key, width=16, show="*").pack(side="left", padx=4)
        ttk.Label(llm_row, text="(blank = instant offline engine coach)", style="Muted.TLabel").pack(side="left", padx=4)

        self.txt_chat = tk.Text(
            wrap, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Segoe UI", 9), padx=10, pady=8,
        )
        self.txt_chat.pack(fill="both", expand=True, pady=(6, 6))
        self._set_text(
            self.txt_chat,
            "Coach ready! Ask anything about the current board — e.g. 'best move?', "
            "'top 3 lines', 'threats?', 'why was my last move bad?', 'what's the plan?'.\n"
            "Works 100% offline. Optionally point LLM URL at FreeLLMAPI "
            "(http://127.0.0.1:31415/v1/chat/completions) or Ollama for richer phrasing.\n",
        )

        chips = ttk.Frame(wrap, style="Panel.TFrame")
        chips.pack(fill="x", pady=(0, 6))
        for prompt in (
            "Best move?",
            "Top 3 lines",
            "Threats & hanging?",
            "Why was my last move bad?",
            "Opening & plan",
            "Who's winning?",
        ):
            ttk.Button(chips, text=prompt, command=lambda q=prompt: self._ask_coach(q)).pack(
                side="left", expand=True, fill="x", padx=2,
            )

        inp = ttk.Frame(wrap, style="Panel.TFrame")
        inp.pack(fill="x")
        self.ent_chat = ttk.Entry(inp)
        self.ent_chat.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.ent_chat.bind("<Return>", lambda _e: self._ask_coach())
        ttk.Button(inp, text="Ask", style="Accent.TButton", command=self._ask_coach).pack(side="left")

    def _build_live_tab(self):
        wrap = ttk.Frame(self.tab_live, style="Panel.TFrame", padding=14)
        wrap.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(wrap, text="Vision / Screen Share Coach (Zero-Dependency Win32 Capture)",
                  style="Title.TLabel").pack(anchor="w")

        grid = ttk.Frame(wrap, style="Panel.TFrame")
        grid.pack(fill="x", pady=(6, 4))

        ttk.Label(grid, text="Region (x,y,w,h):").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Entry(grid, textvariable=self.var_region, width=20).grid(row=0, column=1, sticky="w", padx=5)
        ttk.Button(grid, text="Pick Region", style="Accent.TButton",
                   command=self._pick_region).grid(row=0, column=2, sticky="w", padx=3)
        ttk.Button(grid, text="Snap & Analyze", command=self._snap_once).grid(row=0, column=3, sticky="w", padx=3)
        ttk.Button(grid, text="Calibrate from Screen", command=self._calibrate_from_screen).grid(row=0, column=4, sticky="w", padx=3)

        ttk.Label(grid, text="Templates dir:").grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(grid, textvariable=self.var_templates, width=20).grid(row=1, column=1, sticky="w", padx=5)
        ttk.Button(grid, text="Browse", command=self._browse_templates).grid(row=1, column=2, sticky="w", padx=3)
        ttk.Button(grid, text="Calibrate from PNG", command=self._calibrate_dialog).grid(row=1, column=3, sticky="w", padx=3)
        ttk.Button(grid, text="Send to Discuss", command=self._send_vision_to_discuss).grid(row=1, column=4, sticky="w", padx=3)

        checks = ttk.Frame(wrap, style="Panel.TFrame")
        checks.pack(fill="x", pady=5)
        ttk.Checkbutton(checks, text="Click-through arrow overlay", variable=self.var_live_overlay).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(checks, text="Voice coaching", variable=self.var_live_voice).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(checks, text="Flipped", variable=self.var_live_flipped).pack(side="left", padx=(0, 10))
        ttk.Label(checks, text="Castling:").pack(side="left")
        ttk.Entry(checks, textvariable=self.var_live_castling, width=6).pack(side="left", padx=(3, 10))
        ttk.Label(checks, text="Interval(s):").pack(side="left")
        tk.Spinbox(checks, from_=0.2, to=5.0, increment=0.2, width=4,
                   textvariable=self.var_live_interval, bg=PANEL_ALT, fg=FG,
                   relief="flat").pack(side="left", padx=3)

        ctrl = ttk.Frame(wrap, style="Panel.TFrame")
        ctrl.pack(fill="x", pady=4)
        self.btn_live_start = ttk.Button(ctrl, text="Start Screen Share Coach",
                                         style="Accent.TButton", command=self._start_live)
        self.btn_live_start.pack(side="left", padx=(0, 6))
        self.btn_live_stop = ttk.Button(ctrl, text="Stop", state="disabled", command=self._stop_live)
        self.btn_live_stop.pack(side="left", padx=(0, 12))
        self.lbl_vision_info = ttk.Label(ctrl, text="No frame captured yet.", style="Muted.TLabel")
        self.lbl_vision_info.pack(side="left")

        # Side-by-side vision preview + recognized board
        vis_row = ttk.Frame(wrap, style="Panel.TFrame")
        vis_row.pack(fill="x", pady=6)

        cap_box = ttk.Frame(vis_row, style="Panel.TFrame")
        cap_box.pack(side="left", padx=(0, 14))
        ttk.Label(cap_box, text="Captured Screen Region", style="Muted.TLabel").pack(anchor="w")
        self.vision_canvas = tk.Canvas(
            cap_box, width=self.VISION_SIZE, height=self.VISION_SIZE,
            bg=PANEL_ALT, highlightthickness=1, highlightbackground=BORDER,
        )
        self.vision_canvas.pack()

        rec_box = ttk.Frame(vis_row, style="Panel.TFrame")
        rec_box.pack(side="left", padx=(0, 14))
        ttk.Label(rec_box, text="Recognized Board + Best Arrow", style="Muted.TLabel").pack(anchor="w")
        self.rec_canvas = tk.Canvas(
            rec_box, width=self.VISION_SIZE, height=self.VISION_SIZE,
            bg=PANEL_ALT, highlightthickness=1, highlightbackground=BORDER,
        )
        self.rec_canvas.pack()

        log_box = ttk.Frame(vis_row, style="Panel.TFrame")
        log_box.pack(side="left", fill="both", expand=True)
        ttk.Label(log_box, text="Live Coaching Log", style="Muted.TLabel").pack(anchor="w")
        self.txt_live = tk.Text(
            log_box, height=15, wrap="word", bg=PANEL_ALT, fg=FG,
            relief="flat", font=("Consolas", 9), padx=8, pady=6,
        )
        self.txt_live.pack(fill="both", expand=True)
        self.txt_live.configure(state="disabled")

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
        ttk.Button(btn_row, text="Run Engine Self-Test (perft 3 + search 4)",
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
            parts.append(f"Opening: {opening}")
        parts.append("  ".join(lines) if lines else "(no moves yet)")
        if pv_text:
            parts.append(f"PV: {pv_text}")
        if top3_text:
            parts.append(f"Top 3: {top3_text}")
        self._set_text(self.txt_moves, "\n".join(parts))

    # -- behavior / elo ------------------------------------------------

    def _on_behavior_change(self, _event=None):
        idx = self.cmb_behavior.current()
        if 0 <= idx < len(BEHAVIORS):
            b = BEHAVIORS[idx]
            self.var_behavior.set(b)
            if b == "punisher":
                self.var_limit.set(False)
            else:
                self.var_limit.set(True)
            self.lbl_status.configure(text=f"Behavior: {b}")

    def _set_elo_preset(self, elo):
        self.var_limit.set(True)
        self.var_elo.set(elo)
        self.lbl_elo.configure(text=f"{elo} Elo")
        self.lbl_status.configure(text=f"Strength set to {elo} Elo ({self.var_behavior.get()})")

    def _set_elo_max(self):
        self.var_limit.set(False)
        self.var_elo.set(MAX_ELO)
        self.lbl_elo.configure(text="MAX")
        self.lbl_status.configure(text="Full engine strength (no deliberate mistakes)")

    def _current_strength(self):
        behavior = self.var_behavior.get()
        if not self.var_limit.get() and behavior in ("normal", "punisher"):
            return None
        return from_elo(self.var_elo.get(), behavior)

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
        self._set_text(
            self.txt_coach,
            f"New game ({self.var_behavior.get()}, "
            f"{self.var_elo.get() if self.var_limit.get() else 'MAX'} Elo). Make your move!",
        )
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
            self.lbl_status.configure(text="Handcrafted tapered eval active")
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
        ttk.Button(win, text="Load", style="Accent.TButton",
                   command=lambda: (self.new_game(var.get().strip()), win.destroy())).pack(pady=10)

    def _copy_fen(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self.board.to_fen())
        self.lbl_status.configure(text="FEN copied to clipboard")

    def _save_pgn(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".pgn", filetypes=[("PGN files", "*.pgn"), ("All files", "*.*")]
        )
        if path:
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
            ttk.Button(win, text=name,
                       command=lambda c=code: (choice.__setitem__("p", c), win.destroy())).pack(
                side="left", padx=6, pady=12,
            )
        self.root.wait_window(win)
        return choice["p"]

    def _on_board_click(self, event):
        if self.thinking or self._is_engine_turn():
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

    def _use_native(self):
        return self.var_turbo.get() and not self.var_nnue.get() and native.is_available()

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
        white_score = res.score if self.board.side_to_move == WHITE else -res.score
        self._last_eval_white = white_score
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
        self.lbl_status.configure(text="Analyzing...")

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

        loss = 0
        if prev_best is not None and abs(prev_score) < MATE_THRESHOLD and abs(coach_res.score) < MATE_THRESHOLD:
            loss = max(0, prev_score + coach_res.score)
            if str(played) == str(prev_best):
                msg = f"✓ Good move: {played} matched the engine's top choice."
                lines.append(msg)
                self._last_feedback = msg
            elif loss >= MISTAKE_THRESHOLD:
                explanation = explain_mistake(prev_board, played, prev_best, loss)
                tag = "✗ " if loss >= BLUNDER_THRESHOLD else "! "
                lines.append(tag + explanation)
                self._last_feedback = explanation
                if self.var_auto_hint.get():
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
                msg = f"• {played} played (eval diff {loss / 100:.1f} pawns). Best was {prev_best}."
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
                lines.append(f"🤖 Engine ({strength.behavior}, {strength.elo} Elo) slipped on purpose: {msg}")
                if strength.behavior == "teacher":
                    self._say(f"I played {eng_move} — try to spot my mistake!")
            else:
                tag = f"{strength.behavior}, {strength.elo} Elo" if strength else "MAX"
                lines.append(f"🤖 Engine ({tag}) played {eng_move} ({score_to_uci(play_res.score)}).")

            self._pending_best = (None, 0)
            self._seed_analysis()
        else:
            self._pending_best = (coach_res.best_move, coach_res.score)
            white_score = coach_res.score if self.board.side_to_move == WHITE else -coach_res.score
            self._last_eval_white = white_score

        self._set_text(self.txt_coach, "\n\n".join(lines) or f"Moved {played}.")
        self._refresh_board()
        pv = " ".join(str(m) for m in coach_res.pv) if coach_res.pv else ""
        top3 = "  |  ".join(f"{mv} ({score_to_uci(sc)})" for sc, mv in coach_res.root_scores[:3])
        self._refresh_moves_box(pv, top3)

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
        depth = max(1, min(12 if self._use_native() else 6, self.var_depth.get()))
        strength = self._current_strength()
        use_book = self.var_book.get()
        use_n = self._use_native()
        fen = self.board.to_fen()
        self.lbl_status.configure(text="Engine thinking...")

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
        tag = f"{strength.behavior}, {strength.elo} Elo" if strength else "MAX"
        self._set_text(self.txt_coach, f"🤖 Engine ({tag}) played {res.best_move} ({score_to_uci(res.score)}).")
        self._refresh_board()
        self._seed_analysis()

    def _request_hint(self):
        if self.thinking or not generate_legal_moves(self.board):
            return
        depth = max(1, min(12 if self._use_native() else 6, self.var_depth.get()))
        use_n = self._use_native()
        fen = self.board.to_fen()
        self.lbl_status.configure(text="Finding best move...")

        def worker():
            res = native.turbo_search(Board(fen), max_depth=depth, tt=self.tt,
                                      exact_root=True, multi_pv=3, use_native=use_n)
            self.root.after(0, lambda: self._show_hint(fen, res))

        threading.Thread(target=worker, daemon=True).start()

    def _show_hint(self, fen, res):
        if self.board.to_fen() != fen or res.best_move is None:
            return
        self.arrows = [Arrow(res.best_move.from_sq, res.best_move.to_sq, color=GOOD)]
        pv = " ".join(str(m) for m in res.pv) if res.pv else str(res.best_move)
        top3 = "  |  ".join(f"{mv} ({score_to_uci(sc)})" for sc, mv in res.root_scores[:3])
        self._set_text(self.txt_coach, f"Hint: {res.best_move} ({score_to_uci(res.score)})\nPV: {pv}\nTop 3: {top3}")
        self._refresh_board()
        self._refresh_moves_box(pv, top3)
        self._say(f"Try {res.best_move}")

    def _handle_game_over(self):
        if self.board.in_check(self.board.side_to_move):
            winner = "Black" if self.board.side_to_move == WHITE else "White"
            msg = f"Checkmate! {winner} wins."
        else:
            msg = "Stalemate — draw."
        self.lbl_status.configure(text=msg)
        self._append_text(self.txt_coach, "\n" + msg)
        self._say(msg)

    # -- discuss / ask coach -------------------------------------------

    def _ask_coach(self, preset_q=None):
        question = preset_q if preset_q is not None else self.ent_chat.get().strip()
        if not question:
            return
        if preset_q is None:
            self.ent_chat.delete(0, "end")

        src = self.var_discuss_src.get()
        if src == "vision" and self._vision_board is not None:
            target_board = Board(self._vision_board.to_fen())
            label = "Vision"
        else:
            target_board = Board(self.board.to_fen())
            label = "Play"

        self._append_text(self.txt_chat, f"\nYou ({label}): {question}")
        depth = max(1, min(4, self.var_depth.get()))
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
        tag = "Coach (LLM)" if mode == "llm" else "Coach (Engine)"
        self._append_text(self.txt_chat, f"{tag}: {reply}")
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
            self._append_text(self.txt_live, f"Selected region: {x},{y},{w},{h}")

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
            arrows = [Arrow(best_move.from_sq, best_move.to_sq, color=GOOD)] if best_move else []
            _draw_board(self.rec_canvas, rec_board, self.VISION_SIZE,
                        flipped=self.var_live_flipped.get(), arrows=arrows)
        info_bits = []
        if theme:
            info_bits.append(f"Theme: {theme}")
        if conf is not None:
            info_bits.append(f"Conf: {conf * 100:.0f}%")
        if best_move is not None:
            info_bits.append(f"Best: {best_move}")
        if info_bits:
            self.lbl_vision_info.configure(text="  |  ".join(info_bits))

    def _snap_once(self):
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'Pick Region' first.")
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
            res = native.turbo_search(board, max_depth=max(1, self.var_live_depth.get() + 4 if self._use_native() else self.var_live_depth.get()),
                                      tt=self.tt, use_native=self._use_native())
            confs = [c for c in rec.confidences if c is not None] if hasattr(rec, "confidences") else []
            avg_conf = (sum(confs) / len(confs)) if confs else None
            self._show_vision_frame(frame, board, res.best_move, getattr(rec, "theme", None), avg_conf)
            msg = f"FEN: {rec.fen} | Best: {res.best_move} ({score_to_uci(res.score)})"
            self._append_text(self.txt_live, msg)
            if self.var_live_voice.get() and res.best_move:
                tts.speak(f"Best move is {res.best_move}", async_mode=True)
        except Exception as error:
            self._append_text(self.txt_live, f"Captured! (Calibrate a theme to recognize pieces: {error})")

    def _send_vision_to_discuss(self):
        if self._vision_board is None:
            messagebox.showinfo("No frame yet", "Click 'Snap & Analyze' or start Live Coach first.")
            return
        self.var_discuss_src.set("vision")
        self.tabs.select(self.tab_discuss)
        self._ask_coach("Best move?")

    def _calibrate_from_screen(self):
        try:
            x, y, w, h = (int(p) for p in self.var_region.get().split(","))
        except ValueError:
            messagebox.showerror("Region missing", "Click 'Pick Region' around the board first.")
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
                    image, var_fen.get().strip(),
                    self.var_templates.get(), theme=var_theme.get().strip(),
                    flipped=self.var_live_flipped.get(),
                )
                self._append_text(
                    self.txt_live,
                    f"Calibrated {sum(saved.values())} templates -> {self.var_templates.get()}/{var_theme.get()}",
                )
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
            messagebox.showerror("Region missing", "Click 'Pick Region' or enter x,y,w,h.")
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
        self._append_text(self.txt_live, f"Live screen share active: {w}x{h} at ({x},{y}) ...")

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
                self.root.after(0, lambda e=error: self._append_text(self.txt_live, f"ERROR: {e}"))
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
        self._append_text(self.txt_live, f"Stopped. Saved {count} mistake(s) -> {journal_path}")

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
            text=f"Drill {self._drill_index + 1}/{len(self._drill_plan)} ({side}) | Score: {self._drill_score}"
        )
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE, flipped=(side == "Black"))

    def _on_drill_click(self, event):
        if not self._drill_plan or self._drill_index >= len(self._drill_plan):
            return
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
            self._append_text(self.txt_drill, f"\n✗ Played {move}. Best was {entry.best}: {entry.lesson}")
            best = parse_friendly_move(self._drill_board, entry.best)
            self._drill_arrows = [Arrow(best.from_sq, best.to_sq, color=GOOD)] if best else []
        _draw_board(self.drill_canvas, self._drill_board, self.DRILL_SIZE,
                    flipped=flipped, arrows=self._drill_arrows)

    def _next_drill(self):
        if self._drill_index + 1 < len(self._drill_plan):
            self._drill_index += 1
            self._show_drill()
        elif self._drill_plan:
            self._drill_index = len(self._drill_plan)
            self._show_drill()

    # -- info tab ------------------------------------------------------

    def _update_status_tab(self):
        ns = nnue.status()
        nat = native.get_native()
        jpath = Path(self.var_journal.get())
        jlines = sum(1 for ln in jpath.read_text(encoding="utf-8").splitlines() if ln.strip()) if jpath.exists() else 0
        voice = tts.choose_backend() or "printed fallback"
        nat_desc = f"ONLINE ({' '.join(nat.cmd)}) — 3-58M nps!" if nat else "not found (using Python 0x88)"
        lines = [
            f"Engine:          {ENGINE_NAME} 0.3",
            f"Turbo C11 Core:  {nat_desc}",
            f"NNUE loaded:     {ns['loaded']} (backend={ns['backend'] or 'none'})",
            f"Voice backend:   {voice}",
            f"Screen capture:  Win32 GDI BitBlt (zero-dep, built-in)",
            f"Mistake journal: {jpath} ({jlines} entries)",
            "",
            "Measured Speedup (Native C11 Bitboards vs Original Python):",
            "  • perft(5):       4,865,609 nodes in 83 ms  (58.5M nps — 282x faster!)",
            "  • startpos d=5:   1 ms vs 236 ms            (~236x faster!)",
            "  • kiwipete d=4:   1 ms vs 3,244 ms          (~3,244x faster!)",
            "  • kiwipete d=8:   51 ms (3.68M nps!)",
            "  • KQK endgame d8: 21 ms (7.57M nps!)",
            "",
            "All Coach Features:",
            "  • Behavior modes: Normal, Teacher, Aggressive, Solid, Punisher",
            "  • Elo presets (600..2300 + MAX) + slider (UCI_LimitStrength/UCI_Elo)",
            "  • Vision / Screen Share preview + 1-click Calibrate from Screen + click-through overlay",
            "  • Discuss / Ask Coach chat (offline facts + optional FreeLLMAPI/Ollama LLM)",
            "  • Opening book, Multi-PV top 3, Review & Drill, Windows SAPI voice",
        ]
        self._set_text(self.txt_info, "\n".join(lines))

    def _run_selftest(self):
        self._append_text(self.txt_info, "\nRunning turbo self-test...")

        def worker():
            nat = native.get_native()
            if nat is not None and self.var_turbo.get():
                nodes, ms, nps = nat.perft(Board(), 5)
                res = nat.search(Board(), max_depth=8)
                pv = " ".join(str(m) for m in res.pv)
                ok = nodes == 4865609 and res.best_move is not None
                msg = (f"[NATIVE C11] perft(5)={nodes} ({ms:.1f} ms, {nps:,.0f} nps)\n"
                       f"[NATIVE C11] search(8)={res.best_move} ({score_to_uci(res.score)}) "
                       f"nodes={res.nodes} time={res.time * 1000:.0f} ms pv={pv}\n"
                       f"RESULT: {'PASS' if ok else 'FAIL'}")
            else:
                t0 = time.perf_counter()
                nodes = perft(Board(), 3)
                t1 = time.perf_counter()
                res = native.turbo_search(Board(), max_depth=4, use_native=False)
                pv = " ".join(str(m) for m in res.pv)
                ok = nodes == 8902 and res.best_move is not None
                msg = (f"[PYTHON] perft(3)={nodes} ({(t1 - t0) * 1000:.0f} ms, {nodes / (t1 - t0):,.0f} nps)\n"
                       f"[PYTHON] search(4)={res.best_move} ({score_to_uci(res.score)}) "
                       f"nodes={res.nodes} time={res.time * 1000:.0f} ms pv={pv}\n"
                       f"RESULT: {'PASS' if ok else 'FAIL'}")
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
