"""Minimal image type plus a pure-stdlib PNG codec.

The screen reader must not depend on Pillow/OpenCV, so this module owns
just enough image plumbing for the rest of the pipeline:

- ``Image``: 8-bit RGB pixels plus an optional alpha channel.
- ``load_png`` / ``save_png``: 8-bit, non-interlaced RGB or RGBA PNGs
  (all five scanline filters are supported on decode).
- small pixel helpers used by detection and classification.

Only PNG is supported because screenshots and template sheets are
almost always PNG, and zlib is in the standard library.
"""

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

# Sanity cap: screenshots are at most a few thousand pixels per side.
# Without it, a 100-byte PNG could claim 50000x50000 and force a huge
# allocation before any data is validated.
MAX_DIMENSION = 10000


class Image:
    __slots__ = ("width", "height", "pixels", "alpha")

    def __init__(self, width, height, pixels=None, alpha=None):
        self.width = width
        self.height = height
        self.pixels = pixels if pixels is not None else bytearray(width * height * 3)
        self.alpha = alpha  # bytearray(width * height) or None

    def get(self, x, y):
        i = (y * self.width + x) * 3
        p = self.pixels
        return p[i], p[i + 1], p[i + 2]

    def set(self, x, y, rgb):
        i = (y * self.width + x) * 3
        self.pixels[i:i + 3] = bytes(rgb)

    def crop(self, x0, y0, x1, y1):
        w, h = x1 - x0, y1 - y0
        out = Image(w, h)
        for y in range(h):
            src = ((y0 + y) * self.width + x0) * 3
            dst = y * w * 3
            out.pixels[dst:dst + w * 3] = self.pixels[src:src + w * 3]
        return out

    def fill(self, rgb):
        row = bytes(rgb) * self.width
        for y in range(self.height):
            i = y * self.width * 3
            self.pixels[i:i + len(row)] = row


def luminance(rgb):
    r, g, b = rgb
    return 0.299 * r + 0.587 * g + 0.114 * b


def color_distance(a, b):
    """Manhattan distance -- cheap and good enough for flat-colour UI art."""
    return abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])


# ----------------------------------------------------------------------
# PNG decoding
# ----------------------------------------------------------------------

def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def _unfilter(kind, line, prev, bpp):
    n = len(line)
    if kind == 0:
        return
    if kind == 1:  # Sub
        for i in range(bpp, n):
            line[i] = (line[i] + line[i - bpp]) & 0xFF
    elif kind == 2:  # Up
        for i in range(n):
            line[i] = (line[i] + prev[i]) & 0xFF
    elif kind == 3:  # Average
        for i in range(n):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
    elif kind == 4:  # Paeth
        for i in range(n):
            a = line[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + _paeth(a, b, c)) & 0xFF
    else:
        raise ValueError(f"unknown PNG filter type {kind}")


def load_png(path):
    """Decode an 8-bit, non-interlaced RGB or RGBA PNG into an Image."""
    with open(path, "rb") as f:
        data = f.read()

    if data[:8] != PNG_SIGNATURE:
        raise ValueError(f"{path}: not a PNG file")

    width = height = color_type = None
    idat = bytearray()
    pos = 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        chunk_type = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length  # length + type + payload + crc

        if chunk_type == b"IHDR":
            width, height, bit_depth, color_type, _, _, interlace = struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or color_type not in (2, 6) or interlace != 0:
                raise ValueError(
                    f"{path}: only 8-bit non-interlaced RGB/RGBA PNGs are supported")
        elif chunk_type == b"IDAT":
            idat += chunk
        elif chunk_type == b"IEND":
            break

    if width is None:
        raise ValueError(f"{path}: missing IHDR chunk")
    if width <= 0 or height <= 0 or width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ValueError(f"{path}: implausible dimensions {width}x{height}")

    channels = 3 if color_type == 2 else 4
    stride = width * channels
    expected = height * (stride + 1)  # one filter byte per scanline

    # Bound the decompression so a zlib bomb cannot exhaust memory, and
    # demand the exact size: short data would corrupt the pixel buffer
    # through resizing slice assignment.
    decompressor = zlib.decompressobj()
    try:
        raw = decompressor.decompress(bytes(idat), expected + 1)
    except zlib.error as error:
        raise ValueError(f"{path}: corrupt PNG data ({error})") from error
    if len(raw) != expected:
        raise ValueError(f"{path}: truncated or oversized PNG data")

    pixels = bytearray(width * height * 3)
    alpha = bytearray(width * height) if channels == 4 else None
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        kind = raw[pos]
        pos += 1
        line = bytearray(raw[pos:pos + stride])
        pos += stride
        _unfilter(kind, line, prev, channels)

        for x in range(width):
            src = x * channels
            dst = (y * width + x) * 3
            pixels[dst:dst + 3] = line[src:src + 3]
            if alpha is not None:
                alpha[y * width + x] = line[src + 3]
        prev = line

    return Image(width, height, pixels, alpha)


# ----------------------------------------------------------------------
# PNG encoding (used by the synthetic board generator in tests)
# ----------------------------------------------------------------------

def _chunk(chunk_type, payload):
    body = chunk_type + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)


def save_png(image, path):
    """Encode an Image as an RGB (or RGBA when it has an alpha channel) PNG."""
    channels = 4 if image.alpha is not None else 3
    stride = image.width * channels
    raw = bytearray()
    for y in range(image.height):
        raw.append(0)  # filter: none
        row = y * image.width
        for x in range(image.width):
            i = (row + x) * 3
            raw += image.pixels[i:i + 3]
            if channels == 4:
                raw.append(image.alpha[row + x])

    color_type = 6 if channels == 4 else 2
    header = struct.pack(">IIBBBBB", image.width, image.height, 8, color_type, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(PNG_SIGNATURE)
        f.write(_chunk(b"IHDR", header))
        f.write(_chunk(b"IDAT", zlib.compress(bytes(raw))))
        f.write(_chunk(b"IEND", b""))
