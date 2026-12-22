"""CLI entry point.

Commands:
  perft  <depth> [FEN]   count legal move sequences (move-generator oracle)
  divide <depth> [FEN]   per-root-move perft counts (debugging)
  search <depth> [FEN]   iterative-deepening alpha-beta, prints the PV line
  uci                    speak the Universal Chess Interface on stdin/stdout
"""

import sys
import time

from engine.board import Board
from engine.perft import perft, perft_divide
from engine.search import search, score_to_uci


USAGE = """\
usage:
  python3 main.py perft  <depth> [FEN]
  python3 main.py divide <depth> [FEN]
  python3 main.py search <depth> [FEN]
  python3 main.py uci
  python3 main.py coach --image <board.png> --templates <pieces_dir>
                       [--depth N] [--flipped] [--side w|b] [--castling KQkq] [--speak]
"""


def read_fen(argv, start):
    return " ".join(argv[start:]) if len(argv) > start else Board.START_FEN


def main(argv):
    if len(argv) < 2:
        print(USAGE)
        return 1

    command = argv[1]

    if command in ("perft", "divide"):
        if len(argv) < 3:
            print(USAGE)
            return 1
        depth = int(argv[2])
        board = Board(read_fen(argv, 3))
        start = time.perf_counter()
        if command == "perft":
            nodes = perft(board, depth)
            elapsed = time.perf_counter() - start
            nps = nodes / elapsed if elapsed else 0
            print(f"perft({depth}) = {nodes}  ({elapsed * 1000:.0f} ms, {nps:,.0f} nps)")
        else:
            results, total = perft_divide(board, depth)
            elapsed = time.perf_counter() - start
            for move, count in results.items():
                print(f"{move}: {count}")
            print(f"\ntotal: {total}  ({elapsed * 1000:.0f} ms)")
        return 0

    if command == "search":
        depth = int(argv[2]) if len(argv) > 2 else 4
        board = Board(read_fen(argv, 3))
        result = search(board, max_depth=depth, info=lambda i: print(
            f"info depth {i.depth} score {score_to_uci(i.score)} nodes {i.nodes} "
            f"time {int(i.time * 1000)} pv {i.best_move}"))
        print(f"bestmove {result.best_move} score {score_to_uci(result.score)} "
              f"depth {result.depth} nodes {result.nodes}")
        return 0

    if command == "coach":
        return coach_command(argv[2:])

    if command == "uci":
        from engine.uci import uci_loop
        uci_loop()
        return 0

    print(USAGE)
    return 1


def coach_command(argv):
    options = {
        "image": None, "templates": None, "depth": 3, "flipped": False,
        "side": "w", "castling": "-", "speak": False,
    }
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--flipped":
            options["flipped"] = True
            i += 1
        elif arg == "--speak":
            options["speak"] = True
            i += 1
        elif arg in ("--image", "--templates", "--depth", "--side", "--castling"):
            if i + 1 >= len(argv):
                print(f"{arg} needs a value")
                return 1
            value = argv[i + 1]
            if arg == "--depth":
                try:
                    value = int(value)
                except ValueError:
                    print(f"--depth needs a number, got {value!r}")
                    return 1
            options[arg[2:]] = value
            i += 2
        else:
            print(f"unknown option {arg}")
            return 1

    if not options["image"] or not options["templates"]:
        print("coach needs --image <board.png> and --templates <pieces_dir>")
        return 1

    from coach.app import coach
    from coach.overlay.overlay import HeadlessOverlay
    from coach.screen_reader.image import load_png
    from coach.screen_reader.templates import load_templates
    from coach.voice.tts import speak

    overlay = HeadlessOverlay()
    coaching = coach(
        load_png(options["image"]),
        load_templates(options["templates"]),
        flipped=options["flipped"],
        side_to_move=options["side"],
        castling=options["castling"],
        depth=options["depth"],
        overlay=overlay,
        speaker=speak if options["speak"] else None,
    )

    print(f"FEN:       {coaching.fen}")
    print(f"best move: {coaching.best_move}")
    print(f"score:     {coaching.score}")
    for arrow in overlay.arrows:
        print(f"arrow:     {arrow.from_sq} -> {arrow.to_sq}")
    print(f"tip:       {coaching.tip}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
