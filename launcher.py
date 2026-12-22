"""Packaged entry point for the exe.

Chess GUIs (Arena, Cute Chess, En Croissant) launch an engine with no
arguments and speak UCI over stdin/stdout, so that is the default. Any
arguments fall through to the regular CLI (perft / divide / search /
coach).
"""

import sys

from engine.uci import uci_loop
from main import main


def run():
    if len(sys.argv) == 1:
        uci_loop()
    else:
        raise SystemExit(main(sys.argv))


if __name__ == "__main__":
    run()
