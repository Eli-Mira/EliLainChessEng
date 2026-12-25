"""Interactive chess coach discussion engine (offline-first + optional LLM).

Always gives grounded, accurate answers using the live Board, engine search
(multi-PV top lines), opening book, material balance, hanging pieces, and
tactical checks. When the user supplies an OpenAI-compatible endpoint (e.g.
FreeLLMAPI :31415 or local Ollama :11434), it optionally polishes/expands
the discussion while staying strictly anchored to the engine facts.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from engine import book, native
from engine.attacks import is_square_attacked
from engine.core import BLACK, BOARD_SQUARES, KING, WHITE, piece_color, square_name
from engine.eval import material_value
from engine.movegen import generate_legal_moves
from engine.search import score_to_uci
from engine.tt import TranspositionTable


def _material_balance(board):
    white = black = 0
    for sq in BOARD_SQUARES:
        piece = board.squares[sq]
        if piece is None or piece.upper() == KING:
            continue
        val = material_value(piece)
        if piece.isupper():
            white += val
        else:
            black += val
    return white, black


def _hanging_squares(board, color):
    enemy = color ^ 1
    hung = []
    for sq in BOARD_SQUARES:
        piece = board.squares[sq]
        if piece is None or piece_color(piece) != color or piece.upper() == KING:
            continue
        if is_square_attacked(board, sq, enemy) and not is_square_attacked(board, sq, color):
            hung.append(f"{piece} on {square_name(sq)}")
    return hung


def _endgame_label(board):
    counts = {"P": 0, "N": 0, "B": 0, "R": 0, "Q": 0, "p": 0, "n": 0, "b": 0, "r": 0, "q": 0}
    for sq in BOARD_SQUARES:
        pc = board.squares[sq]
        if pc in counts:
            counts[pc] += 1
    non_pawn = sum(counts[k] for k in ("N", "B", "R", "Q", "n", "b", "r", "q"))
    if non_pawn > 4:
        return ""
    if non_pawn == 0:
        return "Pawn Endgame (focus on opposition & king activity)"
    if (counts["Q"] + counts["q"]) == 1 and non_pawn == 1:
        return "KQ vs K Endgame (box the enemy king to a corner, avoid stalemate)"
    if (counts["R"] + counts["r"]) == 1 and non_pawn == 1:
        return "KR vs K Endgame (use opposition and cut the king off by rank/file)"
    if counts["R"] >= 1 and counts["r"] >= 1 and (counts["Q"] + counts["q"] + counts["N"] + counts["n"] + counts["B"] + counts["b"]) == 0:
        return "Rook Endgame (activate your rook behind passed pawns)"
    return "Endgame (centralize your king and push passed pawns)"


def _position_facts(board, depth=6, tt=None, last_feedback=""):
    tt = tt or TranspositionTable()
    use_d = max(depth, 6) if native.is_available() else min(depth, 4)
    res = native.turbo_search(board, max_depth=use_d, tt=tt, exact_root=True, multi_pv=3)
    side = "White" if board.side_to_move == WHITE else "Black"
    opp = "Black" if board.side_to_move == WHITE else "White"
    w_mat, b_mat = _material_balance(board)
    diff = (w_mat - b_mat) / 100.0
    opening = book.opening_name(board)
    endgame = _endgame_label(board)
    my_hung = _hanging_squares(board, board.side_to_move)
    opp_hung = _hanging_squares(board, board.side_to_move ^ 1)
    in_check = board.in_check(board.side_to_move)
    top3 = [f"{mv} ({score_to_uci(sc)})" for sc, mv in res.root_scores[:3]]
    pv = " ".join(str(m) for m in res.pv) if res.pv else (str(res.best_move) if res.best_move else "(none)")
    return {
        "fen": board.to_fen(),
        "side": side,
        "opp": opp,
        "eval_text": score_to_uci(res.score),
        "score": res.score,
        "best_move": str(res.best_move) if res.best_move else "(none)",
        "pv": pv,
        "top3": top3,
        "mat_diff": diff,
        "opening": opening,
        "endgame": endgame,
        "my_hung": my_hung,
        "opp_hung": opp_hung,
        "in_check": in_check,
        "last_feedback": last_feedback,
        "legal_count": len(generate_legal_moves(board)),
    }


def answer_offline(question, facts):
    q = (question or "").strip().lower()
    side = facts["side"]
    opp = facts["opp"]
    best = facts["best_move"]
    ev = facts["eval_text"]

    if any(w in q for w in ("top", "line", "candidate", "option", "alternative", "multi")):
        lines = "\n".join(f"  {i + 1}. {t}" for i, t in enumerate(facts["top3"])) or f"  1. {best}"
        return f"Top engine lines for {side} ({ev}):\n{lines}\nMain PV: {facts['pv']}"

    if any(w in q for w in ("threat", "danger", "hang", "blunder", "attack", "safe", "king")):
        parts = []
        if facts["in_check"]:
            parts.append(f"{side} is currently IN CHECK — answer it first ({best}).")
        if facts["my_hung"]:
            parts.append(f"Undefended {side} piece(s): {', '.join(facts['my_hung'])}.")
        else:
            parts.append(f"No undefended {side} pieces right now.")
        if facts["opp_hung"]:
            parts.append(f"Targets! Undefended {opp} piece(s): {', '.join(facts['opp_hung'])}.")
        parts.append(f"Best reply: {best} (PV: {facts['pv']}).")
        return " ".join(parts)

    if any(w in q for w in ("why", "mistake", "bad", "wrong", "last")):
        if facts["last_feedback"]:
            return f"About your last move: {facts['last_feedback']}\nFrom here, {side}'s best move is {best} ({ev})."
        return f"No mistake logged yet this turn. Current eval is {ev}; best for {side} is {best} (PV: {facts['pv']})."

    if any(w in q for w in ("win", "score", "eval", "material", "ahead", "behind")):
        md = facts["mat_diff"]
        mat_msg = "Material is equal." if abs(md) < 0.1 else (
            f"White is up {md:+.1f} pawns of material." if md > 0 else f"Black is up {-md:+.1f} pawns of material."
        )
        return f"Position eval ({side} to move): {ev}. {mat_msg} Best continuation: {facts['pv']}."

    if any(w in q for w in ("open", "plan", "idea", "strategy", "help", "what should", "hint", "best")):
        bits = []
        if facts.get("endgame"):
            bits.append(f"Phase: {facts['endgame']}.")
        elif facts["opening"]:
            bits.append(f"Opening: {facts['opening']}.")
        bits.append(f"Best move for {side}: {best} ({ev}).")
        if facts["opp_hung"]:
            bits.append(f"Check tactical targets: {', '.join(facts['opp_hung'])}.")
        elif facts["my_hung"]:
            bits.append(f"Protect your undefended piece(s): {', '.join(facts['my_hung'])}.")
        else:
            bits.append("Improve your least active piece and check forcing moves (checks, captures, threats).")
        bits.append(f"Expected line: {facts['pv']}")
        return " ".join(bits)

    return (
        f"[{side} to move | {ev}] Best move: {best} (PV: {facts['pv']}).\n"
        f"Top lines: {', '.join(facts['top3']) or best}."
        + (f"\nTargets: {', '.join(facts['opp_hung'])}" if facts["opp_hung"] else "")
        + (f"\nDefend: {', '.join(facts['my_hung'])}" if facts["my_hung"] else "")
    )


def _ask_llm(question, facts, endpoint, api_key="", model="auto", timeout=8.0):
    system = (
        "You are EliLainChessEng, a sharp, concise chess coach. "
        "Ground every answer ONLY in the engine facts provided. Never invent illegal moves. "
        "Keep answers to 2-4 crisp sentences focused on helping the player improve."
    )
    user = (
        f"Engine facts (JSON): {json.dumps(facts)}\n"
        f"Player question: {question}"
    )
    payload = json.dumps({
        "model": model or "auto",
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0.4,
        "max_tokens": 220,
    }).encode("utf-8")

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    req = urllib.request.Request(endpoint, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return data["choices"][0]["message"]["content"].strip()


def discuss(board, question, depth=3, tt=None, last_feedback="",
            llm_url="", api_key="", model="auto"):
    """Answer a coaching question about ``board`` (offline-first, optional LLM)."""
    facts = _position_facts(board, depth=depth, tt=tt, last_feedback=last_feedback)
    if llm_url and llm_url.strip():
        try:
            reply = _ask_llm(question, facts, llm_url.strip(), api_key=api_key.strip(), model=model)
            if reply:
                return reply, facts, "llm"
        except (OSError, ValueError, KeyError, urllib.error.URLError, TimeoutError):
            pass
    return answer_offline(question, facts), facts, "offline"
