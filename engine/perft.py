"""Perft: count leaf nodes of the legal-move tree.

Perft is the oracle for move-generator correctness. Any discrepancy with
a reference engine's numbers means the generator has a bug -- usually a
missing edge case (en passant, castling through check, promotion
captures). Divide mode prints counts per root move to pinpoint the
failing branch.
"""

from .movegen import generate_legal_moves


def perft(board, depth):
    if depth == 0:
        return 1
    moves = generate_legal_moves(board)
    if depth == 1:
        return len(moves)
    nodes = 0
    for move in moves:
        board.make_move(move)
        nodes += perft(board, depth - 1)
        board.unmake_move()
    return nodes


def perft_divide(board, depth):
    """Return ({move: leaf count}, total) for each root move."""
    results = {}
    total = 0
    for move in generate_legal_moves(board):
        board.make_move(move)
        count = perft(board, depth - 1)
        board.unmake_move()
        results[str(move)] = count
        total += count
    return results, total
