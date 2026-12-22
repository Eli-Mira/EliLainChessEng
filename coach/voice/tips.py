"""Turn engine output into one short spoken coaching tip.

Two layers:
- a deterministic template that always works offline, and
- an optional rewriter (any callable text -> text, e.g. an
  OpenAI-compatible chat model) for more natural phrasing.

The rewriter is injected rather than imported so the module stays
dependency-free and testable without a network.
"""

from dataclasses import dataclass

# A swing of this many centipawns is worth calling out as a big chance.
BIG_SWING = 150


@dataclass(frozen=True)
class MoveContext:
    fen: str
    best_move: str            # UCI, e.g. 'g1f3'
    score: int                # centipawns, from the side to move's view
    mate_in: int | None = None  # plies to mate (signed), if forced
    previous_score: int | None = None  # analysis of the position before


def template_tip(ctx):
    if ctx.mate_in is not None:
        if ctx.mate_in > 0:
            return f"There is a forced mate in {ctx.mate_in}. Play {ctx.best_move}."
        return f"Careful, you are getting mated. Best defence is {ctx.best_move}."

    pawns = ctx.score / 100

    if ctx.previous_score is not None:
        swing = ctx.score - ctx.previous_score
        if swing >= BIG_SWING:
            return (f"Big opportunity: {ctx.best_move} gains about "
                    f"{swing / 100:.1f} pawns.")
        if swing <= -BIG_SWING:
            return f"The position got worse. Best now is {ctx.best_move}."

    if ctx.score >= BIG_SWING:
        return f"You are winning. {ctx.best_move} keeps the advantage ({pawns:+.1f})."
    if ctx.score <= -BIG_SWING:
        return f"You are under pressure. Play {ctx.best_move} to hold on."
    return f"The best move is {ctx.best_move} ({pawns:+.1f})."


def generate_tip(ctx, rewriter=None):
    """Template tip, optionally rewritten by an LLM. Never raises."""
    draft = template_tip(ctx)
    if rewriter is None:
        return draft
    try:
        return rewriter(draft) or draft
    except Exception:
        return draft
