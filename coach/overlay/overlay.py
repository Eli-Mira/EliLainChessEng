"""Click-through, always-on-top arrow overlay.

The drawing geometry is pure functions (testable headless); the tkinter
window is only created where a display exists. On Windows the window is
made click-through with the layered/transparent extended styles so the
coach never steals clicks from the chess GUI underneath. Elsewhere it
degrades to a translucent always-on-top window.
"""

import sys
from dataclasses import dataclass

from engine.core import file_of, rank_of


@dataclass(frozen=True)
class Arrow:
    from_sq: int
    to_sq: int
    color: str = "#2ecc71"
    width: int = 5


def square_center(board_bbox, sq, flipped=False):
    """Pixel centre of square sq inside bbox (x0, y0, x1, y1).

    The bbox is the board as displayed: rank 1 at the bottom unless the
    board is flipped.
    """
    x0, y0, x1, y1 = board_bbox
    cell_w = (x1 - x0) / 8
    cell_h = (y1 - y0) / 8
    col = 7 - file_of(sq) if flipped else file_of(sq)
    row = rank_of(sq) if flipped else 7 - rank_of(sq)
    return (x0 + (col + 0.5) * cell_w, y0 + (row + 0.5) * cell_h)


class HeadlessOverlay:
    """No-op overlay used without a display (tests, servers)."""

    def __init__(self):
        self.arrows = []

    def set_arrows(self, arrows):
        self.arrows = list(arrows)

    def run(self):
        pass


class Overlay:
    def __init__(self, board_bbox, flipped=False, padding=0):
        self.board_bbox = board_bbox
        self.flipped = flipped
        self.padding = padding
        self.arrows = []
        self.root = None
        self.canvas = None

    # -- window ---------------------------------------------------------

    def _ensure_window(self):
        import tkinter as tk

        x0, y0, x1, y1 = self.board_bbox
        pad = self.padding
        root = tk.Tk()
        root.overrideredirect(True)  # frameless
        root.attributes("-topmost", True)
        root.geometry(f"{x1 - x0 + 2 * pad}x{y1 - y0 + 2 * pad}+{x0 - pad}+{y0 - pad}")

        canvas = tk.Canvas(root, highlightthickness=0)
        if sys.platform == "win32":
            # A magic colour made fully transparent -> only the arrows show.
            canvas.configure(bg="magenta")
            root.attributes("-transparentcolor", "magenta")
        else:
            root.attributes("-alpha", 0.35)  # whole-window translucency
        canvas.pack(fill="both", expand=True)

        self.root = root
        self.canvas = canvas
        self.click_through = self._make_click_through(root)

    @staticmethod
    def _make_click_through(window):
        """Windows: WS_EX_LAYERED | WS_EX_TRANSPARENT lets clicks pass."""
        if sys.platform != "win32":
            return False
        import ctypes

        user32 = ctypes.windll.user32
        hwnd = user32.GetParent(window.winfo_id()) or window.winfo_id()
        gwl_exstyle = -20
        ws_ex_layered = 0x00080000
        ws_ex_transparent = 0x00000020
        style = user32.GetWindowLongW(hwnd, gwl_exstyle)
        user32.SetWindowLongW(hwnd, gwl_exstyle, style | ws_ex_layered | ws_ex_transparent)
        return True

    # -- drawing --------------------------------------------------------

    def set_arrows(self, arrows):
        self.arrows = list(arrows)
        if self.canvas is not None:
            self._draw()

    def _draw(self):
        canvas = self.canvas
        canvas.delete("all")
        origin_x = self.board_bbox[0] - self.padding
        origin_y = self.board_bbox[1] - self.padding

        for arrow in self.arrows:
            x0, y0 = square_center(self.board_bbox, arrow.from_sq, self.flipped)
            x1, y1 = square_center(self.board_bbox, arrow.to_sq, self.flipped)
            canvas.create_line(
                x0 - origin_x, y0 - origin_y, x1 - origin_x, y1 - origin_y,
                arrow="last", fill=arrow.color, width=arrow.width,
                arrowshape=(16, 20, 8),
            )

    def run(self):
        self._ensure_window()
        self._draw()
        self.root.mainloop()
