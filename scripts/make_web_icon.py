# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Draw the rex web icon (a T-rex in side profile, two flat colours) and write ``rex-web.svg``, ``rex-web-32.png``,
``rex-web-128.png`` and ``favicon.ico`` into ai_runtime_rex/web/static. Dev script, Python standard library only:
the SVG and the PNGs come from the same polygon list, so they always agree.

    python scripts/make_web_icon.py [OUTPUT_DIR]
"""
import struct
import sys
import zlib
from pathlib import Path

GRID = 64                                   # drawing grid
BODY = (46, 157, 92, 255)                   # mid green: readable on light and dark tab bars
EYE = (14, 40, 24, 255)
BODY_HEX, EYE_HEX = "#2e9d5c", "#0e2818"
# Side profile, facing right: tail tip, back, neck, head, jaw, chest, tiny arm, leg, foot, belly, tail underside.
BODY_POLY = [(1, 32), (14, 27), (24, 22), (31, 17), (36, 9), (41, 5), (57, 5), (62, 8), (62, 15), (59, 19), (51, 20),
             (46, 22), (44, 29), (50, 31), (50, 35), (44, 35), (45, 42), (47, 49), (47, 58), (56, 60), (56, 63),
             (33, 63), (33, 56), (31, 50), (26, 44), (22, 38), (14, 35), (8, 36)]
EYE_POLY = [(49, 8), (52, 8), (52, 11), (49, 11)]
SIZES_ICO = (16, 32, 48)


def inside(poly, x, y):
    """Even-odd point-in-polygon test."""
    hit = False
    n = len(poly)
    for i in range(n):
        (x1, y1), (x2, y2) = poly[i], poly[(i + 1) % n]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def render(size, ss=4):
    """size*size RGBA pixels (row by row), anti-aliased by ss*ss supersampling; the background is transparent."""
    out = []
    scale = GRID / size
    for py in range(size):
        for px in range(size):
            body = eye = 0
            for sy in range(ss):
                for sx in range(ss):
                    x = (px + (sx + 0.5) / ss) * scale
                    y = (py + (sy + 0.5) / ss) * scale
                    if inside(EYE_POLY, x, y):
                        eye += 1
                    elif inside(BODY_POLY, x, y):
                        body += 1
            n = ss * ss
            cover = body + eye
            if not cover:
                out.append((0, 0, 0, 0))
                continue
            col = [(BODY[i] * body + EYE[i] * eye) // cover for i in range(3)]
            out.append((col[0], col[1], col[2], 255 * cover // n))
    return out


def png(size):
    px = render(size)
    raw = b"".join(b"\x00" + b"".join(bytes(p) for p in px[y * size:(y + 1) * size]) for y in range(size))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ico():
    images = [png(s) for s in SIZES_ICO]
    head = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for s, data in zip(SIZES_ICO, images):
        entries += struct.pack("<BBBBHHII", s, s, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return head + entries + b"".join(images)


def svg():
    def pts(poly):
        return " ".join("%d,%d" % p for p in poly)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="256" height="256">\n'
            '  <title>rex web: T-rex</title>\n'
            '  <polygon points="%s" fill="%s"/>\n'
            '  <polygon points="%s" fill="%s"/>\n'
            '</svg>\n') % (GRID, GRID, pts(BODY_POLY), BODY_HEX, pts(EYE_POLY), EYE_HEX)


def write_all(folder):
    folder = Path(folder)
    (folder / "rex-web.svg").write_bytes(svg().encode("utf-8"))
    (folder / "rex-web-32.png").write_bytes(png(32))
    (folder / "rex-web-128.png").write_bytes(png(128))
    (folder / "favicon.ico").write_bytes(ico())


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "ai_runtime_rex" / "web" / "static"
    write_all(target)
    print("written to", target)
