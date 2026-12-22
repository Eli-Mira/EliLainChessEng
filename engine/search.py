"""Negamax alpha-beta search with quiescence.

Design notes
- Negamax: one routine serves both sides; the score is always from the
  side to move's perspective, so the parent simply negates the child.
- Alpha-beta: a branch is cut as soon as it cannot improve on a score
  already proven elsewhere in the tree.
- Quiescence: at depth 0 only captures and promotions keep being
  searched, so a leaf is not scored in the middle of an exchange (the
  horizon effect).
- MVV-LVA ordering: most valuable victim, least valuable attacker
  first. Good captures raise alpha early, which makes alpha-beta prune
  far more.
- Iterative deepening: search depth 1, 2, 3... and keep the last fully
  completed result. The previous best move is searched first, and a time
  limit can stop between iterations without losing a usable move.
"""

import time
from typing import NamedTuple

from .core import (
    WHITE, PAWN, CAPTURE, EN_PASSANT, PROMOTION, Move,
)
from .eval import evaluate, material_value
from .movegen import generate_legal_moves

INF = 1_000_000
MATE = 100_000
MATE_THRESHOLD = MATE - 1000  # scores beyond this are forced mates


class SearchInfo(NamedTuple):
    depth: int
    score: int
    best_move: Move | None
    nodes: int
    time: float


class SearchResult(NamedTuple):
    best_move: Move | None
    score: int
    depth: int
    nodes: int
    time: float


class _SearchStopped(Exception):
    """Raised inside the tree when a stop flag or deadline fires."""


def score_to_uci(score):
    """Format a score for UCI info output: 'cp N' or 'mate N'."""
    if abs(score) >= MATE_THRESHOLD:
        plies = MATE - abs(score)
        moves = (plies + 1) // 2
        return f"mate {moves if score > 0 else -moves}"
    return f"cp {score}"


class _Search:
    def __init__(self, board, stop_event=None, deadline=None):
        self.board = board
        self.nodes = 0
        self.stop_event = stop_event
        self.deadline = deadline

    def check_stop(self):
        self.nodes += 1
        # Checking the clock costs more than a node, so only every 2048.
        if self.nodes & 2047:
            return
        if self.stop_event is not None and self.stop_event.is_set():
            raise _SearchStopped
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise _SearchStopped

    def order_moves(self, moves):
        board = self.board
        squares = board.squares

        def score(move):
            value = 0
            if move.flags & (CAPTURE | PROMOTION):
                victim = squares[move.to_sq]
                if move.flags & EN_PASSANT:
                    victim = PAWN
                if victim is not None:
                    value = 10 * material_value(victim) - material_value(squares[move.from_sq])
                if move.promo:
                    value += 900  # promotion is nearly always forcing
            return -value  # sorted() ascending -> highest value first

        return sorted(moves, key=score)

    def quiescence(self, alpha, beta, ply):
        self.check_stop()
        board = self.board
        in_check = board.in_check(board.side_to_move)

        if not in_check:
            # Standing pat is only allowed when not in check: in check,
            # every legal reply is a forced evasion, not a quiet option.
            stand_pat = evaluate(board)
            if stand_pat >= beta:
                return beta
            if stand_pat > alpha:
                alpha = stand_pat
            moves = [m for m in generate_legal_moves(board) if m.flags & (CAPTURE | PROMOTION)]
        else:
            moves = generate_legal_moves(board)
            if not moves:
                return -MATE + ply  # checkmate at the horizon

        for move in self.order_moves(moves):
            board.make_move(move)
            score = -self.quiescence(-beta, -alpha, ply + 1)
            board.unmake_move()

            if score >= beta:
                return beta
            if score > alpha:
                alpha = score

        return alpha

    def negamax(self, depth, alpha, beta, ply):
        self.check_stop()

        if depth <= 0:
            return self.quiescence(alpha, beta, ply)

        board = self.board
        if board.halfmove >= 100 and not board.in_check(board.side_to_move):
            return 0  # fifty-move rule (a mate on the 100th halfmove still counts)

        moves = generate_legal_moves(board)
        if not moves:
            # Mate is scored relative to the root so the engine prefers
            # faster mates (smaller ply = better score).
            return -MATE + ply if board.in_check(board.side_to_move) else 0

        best = -INF
        for move in self.order_moves(moves):
            board.make_move(move)
            score = -self.negamax(depth - 1, -beta, -alpha, ply + 1)
            board.unmake_move()

            if score > best:
                best = score
                if score > alpha:
                    alpha = score
                    if alpha >= beta:
                        break  # fail-high: opponent would avoid this line

        return best

    def search_root(self, depth, previous_best=None):
        board = self.board
        alpha, beta = -INF, INF
        best_score, best_move = -INF, None

        moves = generate_legal_moves(board)
        if not moves:
            return (-MATE if board.in_check(board.side_to_move) else 0), None

        moves = self.order_moves(moves)
        if previous_best is not None and previous_best in moves:
            moves.remove(previous_best)
            moves.insert(0, previous_best)

        for move in moves:
            board.make_move(move)
            score = -self.negamax(depth - 1, -beta, -alpha, 1)
            board.unmake_move()

            if score > best_score:
                best_score, best_move = score, move
                if score > alpha:
                    alpha = score

        return best_score, best_move


def search(board, max_depth=4, time_limit=None, stop_event=None, info=None):
    """Iterative-deepening alpha-beta.

    ``info`` is called after each completed depth with a SearchInfo,
    which the UCI layer formats as an info line.
    """
    deadline = time.monotonic() + time_limit if time_limit is not None else None
    searcher = _Search(board, stop_event, deadline)
    start = time.monotonic()

    best_move, best_score, completed = None, 0, 0
    previous_best = None
    root_history = board.history_length

    try:
        for depth in range(1, max_depth + 1):
            score, move = searcher.search_root(depth, previous_best)

            best_move, best_score, completed = move, score, depth
            previous_best = move

            if info is not None:
                info(SearchInfo(depth, score, move, searcher.nodes, time.monotonic() - start))

            if abs(score) >= MATE_THRESHOLD:
                break  # a forced mate is already proven; deeper adds nothing
    except _SearchStopped:
        pass  # deadline or stop flag: keep the last completed iteration
    finally:
        board.unwind(root_history)

    return SearchResult(best_move, best_score, completed, searcher.nodes, time.monotonic() - start)
