"""Live coaching: watch board frames and coach every new position once.

How it works
- Each frame is recognized to a piece placement (see screen_reader).
- Frames whose placement did not change are ignored.
- When the placement changed, the move actually played is found by
  matching the difference against the legal moves of the previous
  position -- no GUI hook needed.
- The engine scores the new position; comparing that score with the one
  from before the move yields how much the played move gave up. Real
  mistakes are appended to a journal for post-game review.

Intended for permitted settings: local boards, casual games, analysis
or training mode. Engine hints during rated online games violate fair
play rules on every major site.
"""

import json
from dataclasses import dataclass

from engine import native
from engine.board import Board
from engine.core import BLACK, WHITE, Move, piece_color
from engine.movegen import generate_legal_moves
from engine.search import MATE_THRESHOLD, score_to_uci

from .overlay.overlay import Arrow
from .review import explain_mistake
from .screen_reader.recognize import recognize

# Eval losses (centipawns) that turn a played move into feedback tiers.
MISTAKE_THRESHOLD = 100
BLUNDER_THRESHOLD = 300


@dataclass(frozen=True)
class FrameResult:
    fen: str
    played: Move | None   # the move that led to this position
    best: Move | None     # engine's best move in this position
    score: int            # side to move's view, centipawns
    loss: int | None      # centipawns the played move gave up
    tip: str
    kind: str = "info"    # start | good | ok | inaccuracy | blunder | opponent | hint
    is_player_move: bool = False
    is_player_turn: bool = True
    previous_best: Move | None = None
    theme: str = ""
    confidence: float | None = None


def expand_placement(placement):
    """FEN piece field -> 64 entries indexed rank*8+file."""
    pieces = [None] * 64
    rank, file = 7, 0
    for ch in placement:
        if ch == "/":
            rank -= 1
            file = 0
        elif ch.isdigit():
            file += int(ch)
        else:
            pieces[rank * 8 + file] = ch
            file += 1
    return pieces


def infer_mover(previous, current):
    """Best-effort colour of the side that just moved, from two placements.

    A piece that *appeared* belongs to the mover (covers captures, en
    passant and promotions). When nothing appeared (castling), every
    changed square holds the same colour, which is then the mover.
    """
    prev = expand_placement(previous)
    new = expand_placement(current)
    changed_colors = set()
    for sq in range(64):
        if prev[sq] == new[sq]:
            continue
        if new[sq] is not None:
            return piece_color(new[sq])
        changed_colors.add(piece_color(prev[sq]))
    return changed_colors.pop() if len(changed_colors) == 1 else None


class LiveCoach:
    """Stateful coach for a running game, fed one board image at a time."""

    def __init__(self, templates, flipped=False, castling="-", depth=2,
                 player_color=None, show_hints=True, use_native=True):
        """player_color: None (both sides), 'w'/'white', or 'b'/'black'.

        When player_color is set, LiveCoach watches *only* that player:
        opponent moves update the board silently without judging or
        journaling them; player moves get full review & mistake logging;
        hints appear on the player's turn.
        """
        self.templates = templates
        self.flipped = flipped
        self.castling = castling
        self.depth = depth
        self.show_hints = show_hints
        self.use_native = use_native
        self.player_color = self._norm_color(player_color)
        self.board = None
        self.journal = []
        self._previous = None  # (best_move, best_score) before the last move
        self._last_theme = ""
        self._last_conf = None

    @staticmethod
    def _norm_color(value):
        if value is None:
            return None
        s = str(value).strip().lower()
        if s in ("w", "white", "0"):
            return WHITE
        if s in ("b", "black", "1"):
            return BLACK
        return None

    def reset(self):
        self.board = None
        self.journal.clear()
        self._previous = None

    # -- frames --------------------------------------------------------

    def on_image(self, image):
        """Coach this frame. Returns None when the position is unchanged."""
        side = "w" if self.board is None or self.board.side_to_move == WHITE else "b"
        recognition = recognize(image, self.templates, flipped=self.flipped,
                                side_to_move=side, castling=self.castling)
        placement = recognition.fen.split()[0]
        self._last_theme = getattr(recognition, "theme", "") or ""
        confs = [c for c in getattr(recognition, "confidences", []) if c is not None]
        self._last_conf = (sum(confs) / len(confs)) if confs else None

        if self.board is not None and placement == self._placement():
            return None  # same position: nothing new to say

        if self.board is None:
            self.board = Board(recognition.fen)
            return self._analyze(None, None, None)

        previous_fen = self.board.to_fen()
        played = self._find_played(placement)

        if played is None:
            # Board edited or misrecognized: resync instead of drifting.
            mover = infer_mover(self._placement(), placement)
            if mover is not None:
                side_now = BLACK if mover == WHITE else WHITE
            else:
                side_now = self.board.side_to_move
            self.board = Board(
                f"{placement} {'w' if side_now == WHITE else 'b'} {self.castling} - 0 1")
            self._previous = None
            return self._analyze(None, None, None)

        previous = self._previous
        self.board.make_move(played)
        return self._analyze(played, previous, previous_fen)

    # -- internals -----------------------------------------------------

    def _placement(self):
        return self.board.to_fen().split()[0]

    def _find_played(self, placement):
        """The legal move of the previous position that explains the frame."""
        for move in generate_legal_moves(self.board):
            self.board.make_move(move)
            matches = self._placement() == placement
            self.board.unmake_move()
            if matches:
                return move
        return None

    def _analyze(self, played, previous, previous_fen):
        use_d = self.depth + 4 if (self.use_native and native.is_available()) else self.depth
        result = native.turbo_search(self.board, max_depth=use_d, use_native=self.use_native)
        best, score = result.best_move, result.score

        # Who *just* moved (opposite of side_to_move)?
        mover = BLACK if self.board.side_to_move == WHITE else WHITE
        is_player_turn = (self.player_color is None or self.board.side_to_move == self.player_color)
        is_player_move = (played is not None and (self.player_color is None or mover == self.player_color))

        loss = None
        previous_best = previous[0] if previous else None
        if played is not None and previous is not None and is_player_move:
            prev_best, prev_score = previous
            if abs(prev_score) < MATE_THRESHOLD and abs(score) < MATE_THRESHOLD:
                loss = max(0, prev_score + score)

        kind = "info"
        if played is None:
            kind = "hint" if (is_player_turn and self.show_hints) else "start"
            if best is None:
                tip = "No legal moves in this position."
            elif is_player_turn and self.show_hints:
                tip = f"Your turn. Hint: {best} ({score_to_uci(score)})."
            elif not is_player_turn:
                tip = "Board synced. Waiting for opponent's move..."
            else:
                tip = f"Board synced. Best move: {best} ({score_to_uci(score)})."
        elif not is_player_move:
            # Opponent moved: do NOT judge or journal them!
            kind = "opponent"
            if is_player_turn and self.show_hints and best is not None:
                tip = f"Opponent played {played}. Your turn — hint: {best} ({score_to_uci(score)})."
            else:
                tip = f"Opponent played {played}. Your turn!"
        else:
            # Player moved: full review + journal ONLY YOUR mistakes!
            if previous_best is not None and played == previous_best:
                kind = "good"
                tip = f"Good move! {played} was the engine's top choice."
            elif loss is not None and loss >= BLUNDER_THRESHOLD:
                kind = "blunder"
                tip = explain_mistake(Board(previous_fen), played, previous_best, loss) if previous_fen else (
                    f"Blunder: {played} loses {loss / 100:.1f} pawns. Better: {previous_best}.")
            elif loss is not None and loss >= MISTAKE_THRESHOLD:
                kind = "inaccuracy"
                tip = explain_mistake(Board(previous_fen), played, previous_best, loss) if previous_fen else (
                    f"Inaccuracy: {played} loses {loss / 100:.1f} pawns. Better: {previous_best}.")
            else:
                kind = "ok"
                tip = f"Solid: {played}." + (f" (Engine slightly preferred {previous_best}.)" if previous_best else "")

            if loss is not None and loss >= MISTAKE_THRESHOLD and previous_best is not None:
                self.journal.append({
                    "fen": previous_fen,
                    "played": str(played),
                    "best": str(previous_best),
                    "loss": loss,
                })

        self._previous = (best, score)
        hint_move = best if (is_player_turn and self.show_hints) else None
        return FrameResult(
            self.board.to_fen(), played, hint_move, score, loss, tip,
            kind=kind,
            is_player_move=is_player_move,
            is_player_turn=is_player_turn,
            previous_best=previous_best if is_player_move else None,
            theme=self._last_theme,
            confidence=self._last_conf,
        )

    @staticmethod
    def _tip(played, previous_best, best, score, loss, previous_fen=None):
        if played is None:
            if best is None:
                return "No legal moves in this position."
            return f"Position set. Best move: {best} ({score_to_uci(score)})."
        if previous_best is not None and played == previous_best:
            return f"Good move: {played} was best."
        if loss is not None and loss >= MISTAKE_THRESHOLD and previous_best is not None and previous_fen:
            return explain_mistake(Board(previous_fen), played, previous_best, loss)
        if loss is not None and loss >= BLUNDER_THRESHOLD:
            return f"Blunder: {played} loses {loss / 100:.1f} pawns. Better: {previous_best}."
        if loss is not None and loss >= MISTAKE_THRESHOLD:
            return f"Inaccuracy: {played} loses {loss / 100:.1f} pawns. Better: {previous_best}."
        if previous_best is not None:
            return f"{played} played; engine prefers {previous_best}."
        return f"{played} played."

    def save_journal(self, path):
        """Write the mistakes as JSON lines, ready for a review trainer."""
        with open(path, "w", encoding="utf-8") as f:
            for entry in self.journal:
                f.write(json.dumps(entry) + "\n")


def run_live(next_frame, coach, overlay=None, speaker=None, on_result=None):
    """Coach frames until next_frame() returns None.

    ``next_frame`` is any callable returning the next board Image (a
    capture function on Windows, an iterator over saved frames in tests).
    """
    while True:
        image = next_frame()
        if image is None:
            return
        result = coach.on_image(image)
        if result is None:
            continue
        if overlay is not None and result.best is not None:
            overlay.set_arrows([Arrow(result.best.from_sq, result.best.to_sq)])
        if speaker is not None:
            speaker(result.tip)
        if on_result is not None:
            on_result(result)
