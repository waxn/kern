import base64
import random
import struct
import zlib

import pytest

from mail import contact_photos, face, parsing, sending
from mail.models import Draft

pytestmark = pytest.mark.django_db


def photo(seed=1) -> bytes:
    """48×48 RGBA that looks like a photo to a compressor: smooth shapes plus noise (the hard case)."""
    rnd = random.Random(seed)
    out = bytearray()
    for y in range(48):
        for x in range(48):
            skin = (x - 24) ** 2 + (y - 20) ** 2 < 180
            base = (214, 170, 140) if skin else (40 + x * 3, 90 + y, 160 - x)
            out += bytes(max(0, min(255, c + rnd.randint(-25, 25))) for c in base) + b"\xff"
    return bytes(out)


def pixels_of(png: bytes) -> tuple[int, int, int, int]:
    """(width, height, bit depth, colour type) from the IHDR, after checking the PNG's chunks are whole."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    i, idat = 8, b""
    while i < len(png):
        n = struct.unpack(">I", png[i:i + 4])[0]
        kind, data = png[i + 4:i + 8], png[i + 8:i + 8 + n]
        assert struct.unpack(">I", png[i + 8 + n:i + 12 + n])[0] == zlib.crc32(kind + data) & 0xFFFFFFFF
        if kind == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", data)
        if kind == b"IDAT":
            idat += data
        i += 12 + n
    w, h, depth, ctype = ihdr[:4]
    assert len(zlib.decompress(idat)) == h * (1 + (w * depth + 7) // 8)
    return w, h, depth, ctype


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_photo_fits_the_header(seed):
    png = face.encode(photo(seed))
    assert len(png) <= face.FACE_MAX
    assert pixels_of(png)[:2] == (48, 48) and pixels_of(png)[3] == 3


def test_flat_picture_keeps_many_colours():
    flat = bytes([200, 30, 30, 255]) * (48 * 24) + bytes([30, 30, 200, 255]) * (48 * 24)
    png = face.encode(flat)
    assert len(png) < 200


def test_wrong_size_is_refused():
    with pytest.raises(face.FaceError):
        face.encode(b"\x00" * 100)


def draft():
    return Draft.objects.create(message_id="face@kern.test", to_addrs=[{"name": "", "addr": "a@b.test"}], subject="Hi",
                                body_html="<p>Hello</p>")


def test_sent_mail_carries_the_face_and_kern_reads_it_back(api):
    r = api.put("/api/face", {"pixels": base64.b64encode(photo()).decode()})
    assert r.status_code == 200 and r.json()["png"].startswith("data:image/png;base64,")
    png = face.get()
    raw, _, _ = sending.build_for_send(draft())
    head = raw.split(b"\r\n\r\n", 1)[0]
    assert b"\r\nFace: " in head and all(len(line) <= 78 for line in head.split(b"\r\n"))
    assert b"=?" not in head.split(b"Face:")[1].split(b"\r\n\r\n")[0]  # never an encoded word
    pm = parsing.parse_message(raw)
    assert contact_photos._b64(str(pm.msg.get("Face"))) == png
    assert pm.text.strip() == "Hello"  # the body is untouched


def test_draft_copy_and_no_picture_leave_mail_alone(api):
    assert b"Face:" not in sending.build_mime(draft())  # no picture set
    api.put("/api/face", {"pixels": base64.b64encode(photo()).decode()})
    assert b"Face:" not in sending.build_mime(draft(), for_draft=True)
    assert api.delete("/api/face").json()["png"] is None
    assert b"Face:" not in sending.build_for_send(draft())[0]


def test_bad_pixels_are_refused(api):
    assert api.put("/api/face", {"pixels": "not base64!"}).status_code == 400
    assert api.put("/api/face", {"pixels": base64.b64encode(b"x" * 10).decode()}).status_code == 400


def test_other_settings_keep_the_picture(api):
    api.put("/api/face", {"pixels": base64.b64encode(photo()).decode()})
    assert api.patch("/api/preferences", {"signature": "x", "from_name": "Me"}).status_code == 200
    assert face.get() is not None
