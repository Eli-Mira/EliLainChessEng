"""Negamax alpha-beta search with quiescence, TT and pruning.

Techniques, in rough order of how much each adds here
- Transposition table: the same position often arrives through many
  move orders; a Zobrist-keyed cache reuses the exact (depth, score)
  result and supplies a best move for ordering.
- Move ordering: TT move first, then MVV-LVA captures, then killer
  moves (quiet moves that caused a cutoff at this ply), then history
  scores (how often a quiet move caused a cutoff anywhere).
- PVS (principal variation search): the first move gets a full window;
  later moves are proved with a zero-window probe and re-searched only
  when they improve alpha.
- Null-move pruning: if passing the turn still fails high against a
  reduced search, the position is good enough to cut. Skipped in check
  and when only pawns remain (zugzwang territory).
- LMR (late move reductions): quiet moves late in the list are searched
  one ply shallower and re-searched fully only if they raise alpha.
- Quiescence: at depth 0 keep searching captures and promotions (or
  every evasion when in check), so leaves are not scored mid-exchange.
- Iterative deepening: keep the last completed depth; a time limit can
  stop between iterations with a usable move in hand.

Known simplification: TT entries are shared across halfmove clocks, so
fifty-move-rule scores can be slightly off in rare positions.
"""

import time
from typing import NamedTuple

from . import book
from .core import (
    PAWN, KNIGHT, BISHOP, ROOK, QUEEN, BOARD_SQUARES, CAPTURE,
    EN_PASSANT, PROMOTION, Move, piece_color,
)
from .eval import evaluate, material_value
from .movegen import generate_captures, generate_legal_moves
from .strength import choose_move
from .tt import TranspositionTable

INF = 1_000_000
MATE = 100_000
MATE_THRESHOLD = MATE - 1000  # scores beyond this are forced mates
MAX_PLY = 128


class SearchInfo(NamedTuple):
    depth: int
    score: int
    best_move: Move | None
    nodes: int
    time: float
    pv: tuple[Move, ...] = ()


class SearchResult(NamedTuple):
    best_move: Move | None
    score: int
    depth: int
    nodes: int
    time: float
    pv: tuple[Move, ...] = ()
    root_scores: tuple[tuple[int, Move], ...] = ()


class _SearchStopped(Exception):
    """Raised inside the tree when a stop flag or deadline fires."""


def score_to_uci(score):
    """Format a score for UCI info output: 'cp N' or 'mate N'."""
    if abs(score) >= MATE_THRESHOLD:
        plies = MATE - abs(score)
        moves = (plies + 1) // 2
        return f"mate {moves if score > 0 else -moves}"
    return f"cp {score}"


def _to_tt(score, ply):
    """Normalize a mate score for storage.

    Search scores are root-relative (they include the ply at which the
    mate happens); TT values must be position-relative so the same entry
    is correct at any ply.
    """
    if score >= MATE_THRESHOLD:
        return score + ply
    if score <= -MATE_THRESHOLD:
        return score - ply
    return score


def _from_tt(score, ply):
    if score >= MATE_THRESHOLD:
        return score - ply
    if score <= -MATE_THRESHOLD:
        return score + ply
    return score


class _Search:
    def __init__(self, board, stop_event=None, deadline=None, tt=None):
        self.board = board
        self.nodes = 0
        self.stop_event = stop_event
        self.deadline = deadline
        self.tt = tt if tt is not None else TranspositionTable()
        # Killers are indexed by ply; history is global, keyed by
        # (side, from, to).
        self.killers = [[None, None] for _ in range(MAX_PLY)]
        self.history = {}
        self._rep_counts = {}

    # -- infrastructure ------------------------------------------------

    def check_stop(self):
        self.nodes += 1
        # Checking the clock costs more than a node, so only every 2048.
        if self.nodes & 2047:
            return
        if self.stop_event is not None and self.stop_event.is_set():
            raise _SearchStopped
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise _SearchStopped

    def order_moves(self, moves, ply=None, tt_move=None):
        board = self.board
        squares = board.squares
        killers = self.killers[ply] if ply is not None else (None, None)

        def score(move):
            if move == tt_move:
                return -1_000_000
            value = 0
            victim = squares[move.to_sq]
            if move.flags & EN_PASSANT:
                victim = PAWN
            if victim is not None:
                value = 10 * material_value(victim) - material_value(squares[move.from_sq])
            if move.promo:
                value += 900
            elif move == killers[0]:
                value += 800
            elif move == killers[1]:
                value += 700
            else:
                value += min(self.history.get((move.from_sq, move.to_sq), 0), 600)
            return -value

        return sorted(moves, key=score)

    @staticmethod
    def _has_non_pawn_material(board, color):
        for sq in BOARD_SQUARES:
            piece = board.squares[sq]
            if (piece is not None and piece_color(piece) == color
                    and piece.upper() in (KNIGHT, BISHOP, ROOK, QUEEN)):
                return True
        return False

    def _remember_cutoff(self, move, depth, ply):
        """Update killer and history heuristics after a quiet cutoff."""
        if move.flags & (CAPTURE | PROMOTION) or ply >= MAX_PLY:
            return
        killers = self.killers[ply]
        if move != killers[0]:
            killers[1] = killers[0]
            killers[0] = move
        key = (move.from_sq, move.to_sq)
        self.history[key] = self.history.get(key, 0) + depth * depth

    # -- quiescence ----------------------------------------------------

    def quiescence(self, alpha, beta, ply):
        self.check_stop()
        board = self.board
        in_check = board.in_check(board.side_to_move)
        stand_pat = -INF

        if not in_check:
            stand_pat = evaluate(board)
            if stand_pat >= beta:
                return beta
            if stand_pat > alpha:
                alpha = stand_pat
            moves = generate_captures(board)
        else:
            moves = generate_legal_moves(board)
            if not moves:
                return -MATE + ply  # checkmate at the horizon

        squares = board.squares
        for move in self.order_moves(moves):
            # Delta pruning: skip captures that cannot plausibly raise alpha.
            if not in_check and not move.promo:
                victim = PAWN if (move.flags & EN_PASSANT) else squares[move.to_sq]
                gain = material_value(victim) if victim is not None else 0
                if stand_pat + gain + 200 < alpha:
                    continue

            board.make_move(move)
            score = -self.quiescence(-beta, -alpha, ply + 1)
            board.unmake_move()

            if score >= beta:
                return beta
            if score > alpha:
                alpha = score

        return alpha

    # -- main search ---------------------------------------------------

    def negamax(self, depth, alpha, beta, ply, allow_null=True):
        self.check_stop()
        board = self.board

        in_check = board.in_check(board.side_to_move)
        # Check extension: never cut off search right in the middle of a check.
        if in_check and ply < MAX_PLY - 4:
            depth += 1

        if depth <= 0:
            return self.quiescence(alpha, beta, ply)

        if board.halfmove >= 100 and not in_check:
            return 0  # fifty-move rule (a mate on the 100th halfmove still counts)

        key = board.hash
        # Repetition check: avoid giving away wins / spot perpetual draws.
        if ply > 0 and self._rep_counts.get(key, 0) >= 1:
            return 0

        alpha_orig = alpha
        entry = self.tt.probe(key)
        tt_move = None
        if entry is not None:
            tt_move = entry.move
            if entry.depth >= depth:
                score = _from_tt(entry.score, ply)
                if entry.flag == TranspositionTable.EXACT:
                    return score
                if entry.flag == TranspositionTable.LOWER and score >= beta:
                    return score
                if entry.flag == TranspositionTable.UPPER and score <= alpha:
                    return score

        # Reverse futility pruning (static null-move) on shallow non-PV nodes.
        is_pv = (beta - alpha) > 1
        if (not is_pv and not in_check and depth <= 2
                and abs(beta) < MATE_THRESHOLD):
            static_eval = evaluate(board)
            margin = 120 * depth
            if static_eval - margin >= beta:
                return static_eval

        # Null-move pruning.
        if (allow_null and not in_check and depth >= 3
                and self._has_non_pawn_material(board, board.side_to_move)):
            board.make_null_move()
            score = -self.negamax(depth - 3, -beta, -beta + 1, ply + 1, allow_null=False)
            board.unmake_move()
            if score >= beta:
                return beta

        moves = generate_legal_moves(board)
        if not moves:
            return -MATE + ply if in_check else 0

        self._rep_counts[key] = self._rep_counts.get(key, 0) + 1
        best = -INF
        best_move = None
        first = True
        move_number = 0

        try:
            for move in self.order_moves(moves, ply, tt_move):
                move_number += 1
                board.make_move(move)

                if first:
                    score = -self.negamax(depth - 1, -beta, -alpha, ply + 1)
                else:
                    reduction = 0
                    if (depth >= 3 and move_number > 3 and not in_check
                            and not move.flags & (CAPTURE | PROMOTION)):
                        killers = self.killers[ply] if ply < MAX_PLY else (None, None)
                        if move != killers[0] and move != killers[1]:
                            reduction = 2 if (depth >= 5 and move_number > 8) else 1

                    # PVS zero-window probe.
                    score = -self.negamax(depth - 1 - reduction, -alpha - 1, -alpha, ply + 1)
                    if reduction and score > alpha:
                        score = -self.negamax(depth - 1, -alpha - 1, -alpha, ply + 1)
                    if alpha < score < beta:
                        score = -self.negamax(depth - 1, -beta, -alpha, ply + 1)

                board.unmake_move()
                first = False

                if score > best:
                    best = score
                    best_move = move
                    if score > alpha:
                        alpha = score
                        if alpha >= beta:
                            self._remember_cutoff(move, depth, ply)
                            break
        finally:
            cnt = self._rep_counts.get(key, 1) - 1
            if cnt <= 0:
                self._rep_counts.pop(key, None)
            else:
                self._rep_counts[key] = cnt

        flag = (TranspositionTable.EXACT if alpha_orig < best < beta
                else TranspositionTable.LOWER if best >= beta
                else TranspositionTable.UPPER)
        self.tt.store(key, depth, _to_tt(best, ply), flag,
                      best_move if alpha_orig < best else None)
        return best

    def search_root(self, depth, previous_best=None, exact_scores=False,
                    alpha=-INF, beta=INF):
        board = self.board
        orig_alpha = alpha
        best_score, best_move = -INF, None
        scores = []

        moves = generate_legal_moves(board)
        if not moves:
            return (-MATE if board.in_check(board.side_to_move) else 0), None, []

        moves = self.order_moves(moves)
        if previous_best is not None and previous_best in moves:
            moves.remove(previous_best)
            moves.insert(0, previous_best)

        root_key = board.hash
        self._rep_counts[root_key] = self._rep_counts.get(root_key, 0) + 1
        try:
            for idx, move in enumerate(moves):
                board.make_move(move)
                if exact_scores:
                    score = -self.negamax(depth - 1, -INF, INF, 1)
                elif idx == 0:
                    score = -self.negamax(depth - 1, -beta, -alpha, 1)
                else:
                    score = -self.negamax(depth - 1, -alpha - 1, -alpha, 1)
                    if alpha < score < beta:
                        score = -self.negamax(depth - 1, -beta, -alpha, 1)
                board.unmake_move()
                scores.append((score, move))

                if score > best_score:
                    best_score, best_move = score, move
                    if not exact_scores and score > alpha:
                        alpha = score
        finally:
            cnt = self._rep_counts.get(root_key, 1) - 1
            if cnt <= 0:
                self._rep_counts.pop(root_key, None)
            else:
                self._rep_counts[root_key] = cnt

        if not exact_scores and best_score <= orig_alpha:
            return best_score, best_move, scores
        return best_score, best_move, scores


def extract_pv(board, tt, root_move=None, max_len=12):
    """Walk the transposition table from ``root_move`` to build a PV line."""
    pv = []
    seen = set()
    history = board.history_length
    try:
        if root_move is not None:
            if root_move not in generate_legal_moves(board):
                return ()
            seen.add(board.hash)
            pv.append(root_move)
            board.make_move(root_move)
        while len(pv) < max_len and tt is not None:
            key = board.hash
            if key in seen:
                break
            entry = tt.probe(key)
            if entry is None or entry.move is None:
                break
            if entry.move not in generate_legal_moves(board):
                break
            seen.add(key)
            pv.append(entry.move)
            board.make_move(entry.move)
    finally:
        board.unwind(history)
    return tuple(pv)


def search(board, max_depth=4, time_limit=None, stop_event=None, info=None, tt=None,
           strength=None, rng=None, exact_root=False, use_book=False):
    """Iterative-deepening alpha-beta with aspiration windows & optional book."""
    start = time.monotonic()
    if use_book and (strength is None or strength.behavior != "teacher"):
        style = strength.behavior if strength is not None else "normal"
        book_move, _ = book.lookup(board, rng=rng, preferred_style=style)
        if book_move is not None:
            if info is not None:
                info(SearchInfo(1, 0, book_move, 1, time.monotonic() - start, (book_move,)))
            return SearchResult(book_move, 0, 1, 1, time.monotonic() - start,
                                (book_move,), ((0, book_move),))

    deadline = time.monotonic() + time_limit if time_limit is not None else None
    searcher = _Search(board, stop_event, deadline, tt)

    if strength is not None:
        max_depth = min(max_depth, strength.depth_cap)
        if rng is None:
            import random
            rng = random.Random()

    best_move, best_score, completed = None, 0, 0
    previous_best = None
    best_pv = ()
    root_scores = []
    root_history = board.history_length
    want_exact = (strength is not None) or exact_root

    try:
        for depth in range(1, max_depth + 1):
            if not want_exact and depth >= 4 and abs(best_score) < MATE_THRESHOLD:
                window = 50
                alpha, beta = best_score - window, best_score + window
                score, move, scores = searcher.search_root(
                    depth, previous_best, exact_scores=False, alpha=alpha, beta=beta)
                if score <= alpha or score >= beta:
                    score, move, scores = searcher.search_root(
                        depth, previous_best, exact_scores=False, alpha=-INF, beta=INF)
            else:
                score, move, scores = searcher.search_root(
                    depth, previous_best, exact_scores=want_exact)

            best_move, best_score, completed = move, score, depth
            previous_best = move
            root_scores = scores
            best_pv = extract_pv(board, searcher.tt, move)

            if info is not None:
                info(SearchInfo(depth, score, move, searcher.nodes,
                                time.monotonic() - start, best_pv))

            if abs(score) >= MATE_THRESHOLD:
                break
    except _SearchStopped:
        pass
    finally:
        board.unwind(root_history)

    ranked = tuple(sorted(root_scores, key=lambda item: item[0], reverse=True))
    if strength is not None and root_scores:
        chosen_score, chosen_move = choose_move(root_scores, strength, rng)
        if chosen_move != best_move:
            best_pv = (chosen_move,)
        best_score, best_move = chosen_score, chosen_move

    return SearchResult(best_move, best_score, completed, searcher.nodes,
                        time.monotonic() - start, best_pv, ranked)
