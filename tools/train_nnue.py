"""Train the tiny NNUE from the engine's own search scores.

Data: positions from semi-random self-play; labels are short search
scores from White's perspective (distillation -- the net learns to
imitate the engine cheaply). This is deliberately small: it proves the
pipeline, not a strong net. Scaling means more data, a bigger hidden
layer, and more epochs -- no structural change.

Usage (needs numpy, e.g. the project's .venv):
    .venv/bin/python tools/train_nnue.py --positions 1500 --out weights/nnue_tiny.json
"""

import argparse
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.board import Board                # noqa: E402
from engine.core import WHITE                # noqa: E402
from engine.movegen import generate_legal_moves  # noqa: E402
from engine.nnue import HIDDEN_SIZE, INPUT_SIZE, Weights, features  # noqa: E402
from engine.search import search             # noqa: E402


def collect_positions(count, depth=1, seed=1):
    """Positions along semi-random games, labelled by a short search."""
    rng = random.Random(seed)
    board = Board()
    rows, labels = [], []

    while len(rows) < count:
        moves = generate_legal_moves(board)
        if not moves:
            board = Board()
            continue

        result = search(board, max_depth=depth)
        value = result.score if board.side_to_move == WHITE else -result.score
        # Mate scores are ±100000; as regression targets they would
        # swamp everything. Clamp to ±10 pawns like most NNUE nets do.
        value = max(-1000, min(1000, value))

        row = np.zeros(INPUT_SIZE, dtype=np.float32)
        row[features(board)] = 1.0
        rows.append(row)
        labels.append(value / 100.0)  # pawns: keeps gradients well scaled

        board.make_move(rng.choice(moves))

    return np.stack(rows), np.asarray(labels, dtype=np.float32)


def train(rows, labels, hidden=HIDDEN_SIZE, epochs=60, learning_rate=0.01, seed=2):
    rng = np.random.default_rng(seed)
    n, inputs = rows.shape

    split = int(n * 0.9)
    x_train, y_train = rows[:split], labels[:split]
    x_val, y_val = rows[split:], labels[split:]

    w1 = rng.normal(0, 0.05, (hidden, inputs)).astype(np.float32)
    b1 = np.full(hidden, 0.01, dtype=np.float32)
    w2 = rng.normal(0, 0.1, hidden).astype(np.float32)
    b2 = np.zeros((), dtype=np.float32)  # 0-d array so Adam updates it in place

    # Adam state -- plain SGD stalls here because the ReLU mask and the
    # tiny second layer make gradients vanish; Adam rescales per weight.
    params = [w1, b1, w2, b2]
    first = [np.zeros_like(p) for p in params]
    second = [np.zeros_like(p) for p in params]
    beta1, beta2, epsilon = 0.9, 0.999, 1e-8

    for epoch in range(epochs):
        # forward
        pre = x_train @ w1.T + b1
        active = np.maximum(pre, 0)
        out = active @ w2 + b2
        error = out - y_train
        loss = float(np.mean(error ** 2))

        # backward (MSE)
        d_out = 2 * error / len(x_train)
        grads = [
            (np.outer(d_out, w2) * (pre > 0)).T @ x_train,
            (np.outer(d_out, w2) * (pre > 0)).sum(axis=0),
            active.T @ d_out,
            np.asarray(d_out.sum(), dtype=np.float32),
        ]

        # Adam update
        step = epoch + 1
        for p, g, m, v in zip(params, grads, first, second):
            m *= beta1
            m += (1 - beta1) * g
            v *= beta2
            v += (1 - beta2) * g * g
            m_hat = m / (1 - beta1 ** step)
            v_hat = v / (1 - beta2 ** step)
            p -= learning_rate * m_hat / (np.sqrt(v_hat) + epsilon)

        val_out = np.maximum(x_val @ w1.T + b1, 0) @ w2 + b2
        val_loss = float(np.mean((val_out - y_val) ** 2))

        if epoch % 10 == 0 or epoch == epochs - 1:
            print(f"epoch {epoch:2d}  train {loss:.4f}  val {val_loss:.4f}")

    correlation = float(np.corrcoef(val_out, y_val)[0, 1])
    print(f"validation correlation: {correlation:.3f}")
    return Weights(w1.tolist(), b1.tolist(), w2.tolist(), float(b2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--positions", type=int, default=1500)
    parser.add_argument("--depth", type=int, default=1)
    parser.add_argument("--epochs", type=int, default=40)
    parser.add_argument("--out", default="weights/nnue_tiny.json")
    args = parser.parse_args()

    print(f"collecting {args.positions} positions (search depth {args.depth}) ...")
    rows, labels = collect_positions(args.positions, depth=args.depth)
    print(f"label range: {labels.min():.2f} .. {labels.max():.2f} pawns")

    weights = train(rows, labels, epochs=args.epochs)
    weights.save(args.out)
    print(f"saved {args.out}")


if __name__ == "__main__":
    main()
