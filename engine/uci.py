"""Minimal UCI front end.

The search runs on a worker thread so the command loop stays responsive:
``stop`` sets an event the search checks every few thousand nodes. All
protocol output is flushed explicitly -- GUIs read pipes, not terminals,
so buffering would look like a hang.

Supported commands (the standard set plus debug extras):
    uci, isready, ucinewgame, position [startpos|fen ...] [moves ...],
    go [depth N] [movetime MS] [wtime/btime/winc/binc ...], stop, quit,
    d (print board), perft N
"""

import random
import sys
import threading

from .board import Board
from .core import WHITE, BLACK, parse_square
from .movegen import generate_legal_moves
from .perft import perft
from .search import search, score_to_uci
from .strength import BEHAVIORS, MAX_ELO, MIN_ELO, from_elo
from .tt import TranspositionTable
from . import native, nnue

ENGINE_NAME = "EliLainChessEng"
ENGINE_VERSION = "0.3"
ENGINE_AUTHOR = "MIRA_HUB"


def parse_move(board, text):
    """Translate a UCI move like 'e2e4' or 'e7e8q' into a Move, or None."""
    if len(text) < 4:
        return None
    if text[0] not in "abcdefgh" or text[1] not in "12345678":
        return None
    if text[2] not in "abcdefgh" or text[3] not in "12345678":
        return None
    promo = text[4].upper() if len(text) > 4 else None
    if promo is not None and promo not in "QRBN":
        return None
    from_sq = parse_square(text[:2])
    to_sq = parse_square(text[2:4])
    for move in generate_legal_moves(board):
        if move.from_sq == from_sq and move.to_sq == to_sq and move.promo == promo:
            return move
    return None


class Uci:
    def __init__(self):
        self.board = Board()
        self.stop_event = threading.Event()
        self.search_thread = None
        self._send_lock = threading.Lock()
        self.tt = TranspositionTable()
        self.limit_strength = False
        self.elo = 1500
        self.behavior = "normal"
        self.own_book = True
        self.multi_pv = 1
        self.turbo_native = True
        self.rng = random.Random()

    # -- output --------------------------------------------------------

    def send(self, text):
        # The search thread and the command loop both write to stdout;
        # the lock keeps every protocol line intact.
        with self._send_lock:
            print(text, flush=True)

    # -- lifecycle -----------------------------------------------------

    def wait_for_search(self):
        if self.search_thread is not None:
            self.search_thread.join()
            self.search_thread = None

    def run(self):
        # Chess GUIs and Windows pipes may send UTF-8 (sometimes with a BOM)
        # while Windows defaults text stdin to cp1252.
        if hasattr(sys.stdin, "reconfigure"):
            try:
                sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
        running = True
        while running:
            line = sys.stdin.readline()
            if not line:
                break
            tokens = line.lstrip("\ufeff").strip().split()
            if not tokens:
                continue
            command = tokens[0]

            # A GUI can send anything; one bad line must not kill the
            # engine (the UCI spec says to ignore what we don't know).
            try:
                if command == "uci":
                    self.send(f"id name {ENGINE_NAME} {ENGINE_VERSION}")
                    self.send(f"id author {ENGINE_AUTHOR}")
                    self.send("option name Hash type spin default 16 min 1 max 512")
                    self.send("option name EvalFile type string default <empty>")
                    self.send("option name UCI_LimitStrength type check default false")
                    self.send(f"option name UCI_Elo type spin default 1500 min {MIN_ELO} max {MAX_ELO}")
                    vars_str = " ".join(f"var {b}" for b in BEHAVIORS)
                    self.send(f"option name CoachBehavior type combo default normal {vars_str}")
                    self.send("option name OwnBook type check default true")
                    self.send("option name MultiPV type spin default 1 min 1 max 5")
                    self.send("option name TurboNative type check default true")
                    self.send("uciok")
                elif command == "isready":
                    self.send("readyok")
                elif command == "setoption":
                    self.cmd_setoption(tokens)
                elif command == "ucinewgame":
                    self.stop_event.set()
                    self.wait_for_search()
                    self.board = Board()
                    self.tt.clear()
                elif command == "position":
                    self.cmd_position(tokens)
                elif command == "go":
                    self.cmd_go(tokens)
                elif command == "stop":
                    self.stop_event.set()
                    self.wait_for_search()
                elif command == "d":
                    self.wait_for_search()
                    print(self.board, flush=True)
                elif command == "perft":
                    self.wait_for_search()
                    depth = int(tokens[1]) if len(tokens) > 1 else 3
                    self.send(str(perft(self.board, depth)))
                elif command == "quit":
                    running = False
                # Unknown commands are ignored, as the spec requires.
            except (ValueError, IndexError) as error:
                self.send(f"info string invalid command: {error}")

        # stdin closed or quit: never leave a search thread behind, or
        # it gets killed mid-write at interpreter shutdown.
        self.stop_event.set()
        self.wait_for_search()

    # -- commands ------------------------------------------------------

    def cmd_setoption(self, tokens):
        """setoption name <name> value <value> -- only Hash is supported."""
        self.stop_event.set()
        self.wait_for_search()
        try:
            name_index = tokens.index("name")
            value_index = tokens.index("value")
        except ValueError:
            return
        name = " ".join(tokens[name_index + 1:value_index]).lower()
        value = " ".join(tokens[value_index + 1:])
        if name == "hash":
            megabytes = max(1, min(512, int(value)))
            # ~64 bytes per entry (list slot + tuple overhead).
            self.tt = TranspositionTable(entries=(megabytes * 1024 * 1024) // 64)
        elif name == "evalfile":
            if value in ("", "<empty>"):
                nnue.clear()
                self.send("info string NNUE cleared (handcrafted eval active)")
            else:
                target = "weights/nnue_tiny.json" if value.lower() in ("default", "builtin") else value
                try:
                    net = nnue.load(target, backend="auto")
                    self.send(f"info string loaded EvalFile {target} (backend={net.backend})")
                except (OSError, RuntimeError, ValueError, KeyError) as error:
                    self.send(f"info string failed to load EvalFile {target}: {error}")
        elif name == "uci_limitstrength":
            self.limit_strength = value.strip().lower() == "true"
        elif name == "uci_elo":
            self.elo = max(MIN_ELO, min(MAX_ELO, int(value)))
        elif name == "coachbehavior":
            b = value.strip().lower()
            if b in BEHAVIORS:
                self.behavior = b
        elif name == "ownbook":
            self.own_book = value.strip().lower() == "true"
        elif name == "multipv":
            self.multi_pv = max(1, min(5, int(value)))
        elif name == "turbonative":
            self.turbo_native = value.strip().lower() == "true"

    def cmd_position(self, tokens):
        self.stop_event.set()
        self.wait_for_search()

        i = 1
        if i < len(tokens) and tokens[i] == "startpos":
            self.board = Board()
            i += 1
        elif i < len(tokens) and tokens[i] == "fen":
            i += 1
            fen_parts = []
            while i < len(tokens) and tokens[i] != "moves":
                fen_parts.append(tokens[i])
                i += 1
            self.board = Board(" ".join(fen_parts))

        if i < len(tokens) and tokens[i] == "moves":
            i += 1
            while i < len(tokens):
                move = parse_move(self.board, tokens[i])
                if move is None:
                    break  # illegal move: ignore it and the rest
                self.board.make_move(move)
                i += 1

    def cmd_go(self, tokens):
        depth = None
        movetime = None
        wtime = btime = None
        winc = binc = 0
        infinite = False

        i = 1
        while i < len(tokens):
            option = tokens[i]
            if option == "depth":
                depth = int(tokens[i + 1])
                i += 2
            elif option == "movetime":
                movetime = int(tokens[i + 1]) / 1000.0
                i += 2
            elif option == "wtime":
                wtime = int(tokens[i + 1])
                i += 2
            elif option == "btime":
                btime = int(tokens[i + 1])
                i += 2
            elif option == "winc":
                winc = int(tokens[i + 1])
                i += 2
            elif option == "binc":
                binc = int(tokens[i + 1])
                i += 2
            elif option == "infinite":
                infinite = True
                i += 1
            else:
                i += 1

        # Very simple clock allocation: spend about a thirtieth of the
        # remaining time plus the increment, never more than half of it.
        if movetime is None and wtime is not None:
            remaining = wtime if self.board.side_to_move == WHITE else btime
            increment = winc if self.board.side_to_move == WHITE else binc
            if remaining is not None:
                budget_ms = max(50, min(remaining // 2, remaining // 30 + increment))
                movetime = budget_ms / 1000.0

        if depth is None:
            depth = 64 if (movetime is not None or infinite) else 4

        self.start_search(depth, movetime)

    def start_search(self, depth, movetime):
        # A new go implicitly stops the previous search. Set the stop flag
        # BEFORE joining, or an infinite search would block this thread
        # (and the command loop that could send 'stop') forever.
        self.stop_event.set()
        self.wait_for_search()
        self.stop_event = threading.Event()

        def run():
            strength = from_elo(self.elo, self.behavior) if (self.limit_strength or self.behavior != "normal") else None
            use_native = self.turbo_native and not nnue.is_loaded()
            result = native.turbo_search(
                self.board,
                max_depth=depth,
                time_limit=movetime,
                stop_event=self.stop_event,
                tt=self.tt,
                strength=strength,
                rng=self.rng,
                exact_root=self.multi_pv > 1,
                use_book=self.own_book,
                multi_pv=self.multi_pv,
                use_native=use_native,
                info=lambda i: self.send(
                    f"info depth {i.depth} score {score_to_uci(i.score)} "
                    f"nodes {i.nodes} nps {int(i.nodes / i.time) if i.time else 0} "
                    f"time {int(i.time * 1000)} pv "
                    f"{' '.join(str(m) for m in (i.pv or ((i.best_move,) if i.best_move else ())))}"),
            )
            if self.multi_pv > 1 and result.root_scores:
                for rank, (sc, mv) in enumerate(result.root_scores[:self.multi_pv], 1):
                    self.send(f"info depth {result.depth} multipv {rank} score {score_to_uci(sc)} pv {mv}")
            if result.best_move is not None:
                self.send(f"bestmove {result.best_move}")
            else:
                self.send("bestmove 0000")

        self.search_thread = threading.Thread(target=run, daemon=True)
        self.search_thread.start()


def uci_loop():
    Uci().run()
