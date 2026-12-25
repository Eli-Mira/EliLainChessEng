"""Packaged entry point for the exe.

Smart default with no arguments:
- Launched interactively (double-clicked on Windows, stdin is a TTY): open
  the full desktop Chess Coach GUI so it immediately works visually.
- Launched by a chess GUI (Arena, Cute Chess, En Croissant, stdin is a
  pipe): speak silent UCI over stdin/stdout as required by the spec.
- Launched with arguments: fall through to the CLI (gui / uci / perft /
  divide / search / coach / live / calibrate / review / drill).
"""

import sys

from engine.uci import uci_loop
from main import main


def _is_interactive():
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError, OSError):
        return False


def run():
    if len(sys.argv) == 1:
        if _is_interactive():
            from coach.gui import run_gui
            run_gui()
        else:
            uci_loop()
    else:
        raise SystemExit(main(sys.argv))


if __name__ == "__main__":
    run()
