"""Grab a screen region with zero required external dependencies.

Backend order:
1. Windows native Win32 GDI BitBlt via ctypes (instant, zero pip deps!)
2. ``mss`` (if installed, cross-platform)
3. Pillow ``ImageGrab`` (if installed)
"""

import sys

from .image import Image


def _capture_win32(x, y, width, height):
    """Zero-dependency Windows screen grab via user32 + gdi32 BitBlt."""
    import ctypes
    from ctypes import wintypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    SRCCOPY = 0x00CC0020
    DIB_RGB_COLORS = 0

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", BITMAPINFOHEADER),
            ("bmiColors", wintypes.DWORD * 3),
        ]

    hwnd = user32.GetDesktopWindow()
    hdc_src = user32.GetWindowDC(hwnd)
    hdc_mem = gdi32.CreateCompatibleDC(hdc_src)
    hbmp = gdi32.CreateCompatibleBitmap(hdc_src, width, height)
    old_obj = gdi32.SelectObject(hdc_mem, hbmp)

    try:
        gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_src, x, y, SRCCOPY)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # top-down DIB
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0

        buf = ctypes.create_string_buffer(width * height * 4)
        rows = gdi32.GetDIBits(hdc_mem, hbmp, 0, height, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if rows != height:
            raise RuntimeError(f"Win32 GetDIBits failed (got {rows}/{height} rows)")

        raw = buf.raw  # BGRA order
        pixels = bytearray(width * height * 3)
        pixels[0::3] = raw[2::4]  # R
        pixels[1::3] = raw[1::4]  # G
        pixels[2::3] = raw[0::4]  # B
        return Image(width, height, pixels)
    finally:
        gdi32.SelectObject(hdc_mem, old_obj)
        gdi32.DeleteObject(hbmp)
        gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(hwnd, hdc_src)


def capture_region(x, y, width, height):
    """Return an Image of the given screen rectangle."""
    if sys.platform == "win32":
        try:
            return _capture_win32(x, y, width, height)
        except Exception:
            pass

    try:
        import mss
    except ImportError:
        mss = None

    if mss is not None:
        with mss.mss() as sct:
            shot = sct.grab({"left": x, "top": y, "width": width, "height": height})
            data = shot.bgra
        pixels = bytearray(width * height * 3)
        pixels[0::3] = data[2::4]
        pixels[1::3] = data[1::4]
        pixels[2::3] = data[0::4]
        return Image(width, height, pixels)

    try:
        from PIL import ImageGrab
    except ImportError:
        raise RuntimeError(
            "screen capture needs Win32 GDI (Windows), 'mss', or 'Pillow'")

    grab = ImageGrab.grab(bbox=(x, y, x + width, y + height)).convert("RGB")
    return Image(width, height, bytearray(grab.tobytes()))
