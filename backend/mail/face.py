"""Your picture on the mail you send: a ``Face`` header.

The Face header (https://quimby.gnus.org/circus/face/) carries a 48×48 PNG, base64-encoded, in the mail
itself: no attachment and no outside lookup. Kern reads it (mail/contact_photos.py), as do Gnus,
Claws Mail and a few others; Gmail and Outlook ignore it (they only show pictures of their own signed-in
accounts, or a domain's BIMI logo). Settings also points to Gravatar, which many apps look up by address.

The header has to stay short, so the PNG may be at most FACE_MAX bytes. There is no image library on the
server: the browser scales your picture to 48×48 and sends its pixels, and here they are reduced to as
many colours as fit (median cut, from 64 down to 2) and written as a palette PNG.

Stored in Preferences.data["face_png"] (base64 of the PNG).
"""

from __future__ import annotations

import base64
import struct
import zlib

from .models import Preferences

SIZE = 48
FACE_MAX = 725  # bytes of PNG; base64 keeps the header under 998 characters a line
PALETTES = (64, 48, 32, 24, 16, 12, 8, 6, 4, 2)
KEY = "face_png"


class FaceError(Exception):
    pass


# --- making the picture -------------------------------------------------------------------


def _median_cut(pixels: list[tuple[int, int, int]], n: int) -> list[tuple[int, int, int]]:
    """Up to ``n`` colours that stand for ``pixels``: split the box with the widest channel range, at its median."""
    boxes = [list(pixels)]
    while len(boxes) < n:
        best, span, chan = None, -1, 0
        for i, box in enumerate(boxes):
            if len(box) < 2:
                continue
            for c in range(3):
                lo, hi = min(p[c] for p in box), max(p[c] for p in box)
                if hi - lo > span:
                    best, span, chan = i, hi - lo, c
        if best is None or span <= 0:
            break
        box = sorted(boxes.pop(best), key=lambda p: p[chan])
        mid = len(box) // 2
        boxes += [box[:mid], box[mid:]]
    return [tuple(sum(p[c] for p in b) // len(b) for c in range(3)) for b in boxes if b]


def _nearest(p, palette) -> int:
    return min(range(len(palette)), key=lambda i: (p[0] - palette[i][0]) ** 2 + (p[1] - palette[i][1]) ** 2
               + (p[2] - palette[i][2]) ** 2)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png(indices: list[int], palette: list[tuple[int, int, int]]) -> bytes:
    depth = 1 if len(palette) <= 2 else 2 if len(palette) <= 4 else 4 if len(palette) <= 16 else 8
    per = 8 // depth
    rows = bytearray()
    for y in range(SIZE):
        rows.append(0)  # no filter: best for palette pictures
        line = indices[y * SIZE:(y + 1) * SIZE]
        for x in range(0, SIZE, per):
            byte = 0
            for k, v in enumerate(line[x:x + per]):
                byte |= v << (8 - depth * (k + 1))
            rows.append(byte)
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE, depth, 3, 0, 0, 0))
            + _chunk(b"PLTE", bytes(c for rgb in palette for c in rgb))
            + _chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + _chunk(b"IEND", b""))


def encode(rgba: bytes) -> bytes:
    """A Face PNG from 48×48 RGBA pixels (transparent parts become white), with as many colours as fit."""
    if len(rgba) != SIZE * SIZE * 4:
        raise FaceError("The picture must be 48 × 48 pixels.")
    pixels = []
    for i in range(0, len(rgba), 4):
        r, g, b, a = rgba[i:i + 4]
        pixels.append(tuple((v * a + 255 * (255 - a)) // 255 for v in (r, g, b)))
    for n in PALETTES:
        palette = _median_cut(pixels, n)
        cache: dict = {}
        indices = [cache.setdefault(p, _nearest(p, palette)) if p not in cache else cache[p] for p in pixels]
        data = _png(indices, palette)
        if len(data) <= FACE_MAX:
            return data
    raise FaceError("That picture is too detailed to fit in an email header.")  # not reached: 2 colours always fit


# --- settings -----------------------------------------------------------------------------


def _row() -> Preferences:
    row, _ = Preferences.objects.get_or_create(pk=1, defaults={"data": {}})
    return row


def get() -> bytes | None:
    raw = (_row().data or {}).get(KEY)
    try:
        return base64.b64decode(raw) if raw else None
    except (ValueError, TypeError):
        return None


def save(rgba: bytes) -> bytes:
    png = encode(rgba)
    row = _row()
    row.data = {**(row.data or {}), KEY: base64.b64encode(png).decode()}
    row.save(update_fields=["data", "updated"])
    return png


def remove() -> None:
    row = _row()
    data = dict(row.data or {})
    if data.pop(KEY, None) is not None:
        row.data = data
        row.save(update_fields=["data", "updated"])


# --- on outgoing mail ---------------------------------------------------------------------


def header(png: bytes) -> bytes:
    """``Face:`` with the picture, folded by hand into lines of at most 78 characters. Not through Python's email
    policy: a long value without spaces could come out as an encoded word, which no reader understands."""
    b64 = base64.b64encode(png).decode()
    lines = [b64[:72]] + [b64[i:i + 76] for i in range(72, len(b64), 76)]  # every line at most 78 characters
    return ("Face: " + "\r\n ".join(lines) + "\r\n").encode("ascii")


def add_to(raw: bytes, png: bytes | None = None) -> bytes:
    """The message with your Face header in its top-level headers (unchanged when you have no picture)."""
    png = get() if png is None else png
    if not png:
        return raw
    end = raw.find(b"\r\n\r\n")
    nl = b"\r\n"
    if end < 0:
        end = raw.find(b"\n\n")
        nl = b"\n"
        if end < 0:
            return raw
    h = header(png) if nl == b"\r\n" else header(png).replace(b"\r\n", b"\n")
    return raw[:end + len(nl)] + h + raw[end + len(nl):]
