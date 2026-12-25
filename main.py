"""CLI entry point.

Commands:
  perft  <depth> [FEN]   count legal move sequences (move-generator oracle)
  divide <depth> [FEN]   per-root-move perft counts (debugging)
  search <depth> [FEN]   iterative-deepening alpha-beta, prints the PV line
  uci                    speak the Universal Chess Interface on stdin/stdout
  gui                    open the interactive desktop chess coach UI
  review --journal F     classify a mistake journal into lessons
  drill  --journal F     interactive drills built from the journal
"""

import sys
import time

from engine.board import Board
from engine.perft import perft, perft_divide
from engine.search import search, score_to_uci


USAGE = """\
usage:
  python3 main.py gui
  python3 main.py perft  <depth> [FEN]
  python3 main.py divide <depth> [FEN]
  python3 main.py search <depth> [FEN]
  python3 main.py uci
  python3 main.py review [--journal FILE]
  python3 main.py drill  [--journal FILE]
  python3 main.py coach --image <board.png> --templates <pieces_dir>
                       [--depth N] [--flipped] [--side w|b] [--castling KQkq] [--speak]
  python3 main.py live --region <x,y,w,h> --templates <pieces_dir>
                       [--interval SEC] [--depth N] [--flipped] [--castling KQkq]
                       [--overlay] [--speak] [--journal FILE]
  python3 main.py calibrate --image <board.png> --fen "<FEN>"
                       [--theme NAME] [--out pieces] [--bbox x0,y0,x1,y1] [--flipped]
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

    if command == "live":
        return live_command(argv[2:])

    if command == "review":
        return review_command(argv[2:])

    if command == "drill":
        return drill_command(argv[2:])

    if command == "calibrate":
        return calibrate_command(argv[2:])

    if command == "gui":
        from coach.gui import run_gui
        run_gui()
        return 0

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


def live_command(argv):
    options = {
        "region": None, "templates": None, "depth": 2, "flipped": False,
        "castling": "-", "interval": 1.0, "speak": False, "overlay": False,
        "journal": "live_journal.jsonl",
    }
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--flipped", "--speak", "--overlay"):
            options[arg[2:]] = True
            i += 1
        elif arg in ("--region", "--templates", "--depth", "--castling",
                     "--interval", "--journal"):
            if i + 1 >= len(argv):
                print(f"{arg} needs a value")
                return 1
            value = argv[i + 1]
            try:
                if arg == "--depth":
                    value = int(value)
                elif arg == "--interval":
                    value = float(value)
            except ValueError:
                print(f"{arg} needs a number, got {value!r}")
                return 1
            options[arg[2:]] = value
            i += 2
        else:
            print(f"unknown option {arg}")
            return 1

    if not options["region"] or not options["templates"]:
        print("live needs --region x,y,width,height and --templates <pieces_dir>")
        return 1

    try:
        x, y, w, h = (int(part) for part in options["region"].split(","))
    except ValueError:
        print("--region must look like x,y,width,height")
        return 1

    import threading
    import time

    from coach.live import LiveCoach, run_live
    from coach.overlay.overlay import Overlay
    from coach.screen_reader.capture import capture_region
    from coach.screen_reader.templates import load_templates
    from coach.voice.tts import speak

    coach = LiveCoach(
        load_templates(options["templates"]),
        flipped=options["flipped"],
        castling=options["castling"],
        depth=options["depth"],
    )

    overlay = None
    if options["overlay"]:
        overlay = Overlay((x, y, x + w, y + h), flipped=options["flipped"])
        threading.Thread(target=overlay.run, daemon=True).start()

    def next_frame():
        time.sleep(options["interval"])
        return capture_region(x, y, w, h)

    print(f"Watching {w}x{h} at ({x}, {y}) -- Ctrl+C to stop.", flush=True)
    try:
        run_live(next_frame, coach,
                 overlay=overlay,
                 speaker=(lambda msg: speak(msg, async_mode=True)) if options["speak"] else None,
                 on_result=lambda result: print(result.tip, flush=True))
    except KeyboardInterrupt:
        pass
    except RuntimeError as error:  # capture unavailable (no mss/Pillow)
        print(error)
        return 1
    finally:
        if overlay is not None:
            overlay.close()
        coach.save_journal(options["journal"])
        print(f"Journal: {options['journal']} ({len(coach.journal)} mistakes)")
    return 0


def calibrate_command(argv):
    options = {
        "image": None, "fen": None, "theme": "default",
        "out": "pieces", "bbox": None, "flipped": False,
    }
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--flipped":
            options["flipped"] = True
            i += 1
        elif arg in ("--image", "--fen", "--theme", "--out", "--bbox"):
            if i + 1 >= len(argv):
                print(f"{arg} needs a value")
                return 1
            options[arg[2:]] = argv[i + 1]
            i += 2
        else:
            print(f"unknown option {arg}")
            return 1

    if not options["image"] or not options["fen"]:
        print('calibrate needs --image <board.png> and --fen "<FEN>" (quoted)')
        return 1

    bbox = None
    if options["bbox"]:
        try:
            bbox = tuple(int(part) for part in options["bbox"].split(","))
        except ValueError:
            print("--bbox must look like x0,y0,x1,y1")
            return 1

    from coach.screen_reader.calibrate import calibrate
    from coach.screen_reader.image import load_png

    try:
        saved = calibrate(load_png(options["image"]), options["fen"],
                          options["out"], theme=options["theme"],
                          bbox=bbox, flipped=options["flipped"])
    except ValueError as error:
        print(error)
        return 1

    print(f"saved {sum(saved.values())} templates into {options['out']}/{options['theme']}")
    for code, count in sorted(saved.items()):
        print(f"  {code}: {count}")
    return 0


def _load_journal(path):
    """Read a JSONL mistake journal into a list of dicts."""
    import json

    entries = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def _review_options(argv):
    options = {"journal": "live_journal.jsonl"}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--journal":
            if i + 1 >= len(argv):
                print("--journal needs a value")
                return None
            options["journal"] = argv[i + 1]
            i += 2
        else:
            print(f"unknown option {arg}")
            return None
    return options


def review_command(argv):
    """Classify a mistake journal into a review plan and print it."""
    from coach.review import build_review, summarize

    options = _review_options(argv)
    if options is None:
        return 1

    try:
        entries = _load_journal(options["journal"])
    except OSError as error:
        print(f"cannot read journal: {error}")
        return 1

    plan = build_review(entries)
    summary = summarize(plan)

    print(f"Reviewed {summary['count']} mistakes from {options['journal']}")
    print("\nQuality:")
    for tier, count in sorted(summary["quality"].items()):
        print(f"  {tier}: {count}")
    print("\nThemes:")
    for theme, count in sorted(summary["themes"].items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {theme}: {count}")
    if summary["tips"]:
        print("\nPractice tips:")
        for tip in summary["tips"]:
            print(f"  {tip}")
    print("\nMistakes:")
    for entry in plan:
        print(f"  [{entry.quality:>11}] {entry.played} vs {entry.best} "
              f"({entry.theme}) -- {entry.lesson}")
    return 0


def drill_command(argv):
    """Run interactive drills built from the mistake journal."""
    from coach.review import build_review, run_drills

    options = _review_options(argv)
    if options is None:
        return 1

    try:
        entries = _load_journal(options["journal"])
    except OSError as error:
        print(f"cannot read journal: {error}")
        return 1

    plan = build_review(entries)
    if not plan:
        print("No mistakes journaled -- play a game with 'live' first.")
        return 0

    score = run_drills(plan)
    print(f"\nDone: {score}/{len(plan)} correct.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
