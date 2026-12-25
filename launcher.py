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


def _hide_console():
    """Detach/hide the attached Windows console when launching the visual GUI."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)  # SW_HIDE
        ctypes.windll.kernel32.FreeConsole()
    except Exception:
        pass


def run():
    if len(sys.argv) == 1:
        if _is_interactive():
            _hide_console()
            from coach.web_server import run_web_ui
            run_web_ui()
        else:
            uci_loop()
    else:
        if sys.argv[1] in ("gui", "web"):
            _hide_console()
            from coach.web_server import run_web_ui
            run_web_ui()
            return
        if sys.argv[1] == "--tk":
            _hide_console()
            from coach.gui import run_gui
            run_gui()
            return
        raise SystemExit(main(sys.argv))


if __name__ == "__main__":
    run()
