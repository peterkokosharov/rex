# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The web icon is our own T-rex (flat shapes), drawn and rasterised by ``scripts/make_web_icon.py`` (stdlib only)."""
import importlib.util
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "ai_runtime_rex" / "web" / "static"
SCRIPT = ROOT / "scripts" / "make_web_icon.py"


def load():
    spec = importlib.util.spec_from_file_location("make_web_icon", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def png_size(data):
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_the_svg_is_a_trex_of_flat_shapes():
    svg = (STATIC / "rex-web.svg").read_text(encoding="utf-8")
    assert "T-rex" in svg and "<polygon" in svg and "<image" not in svg and "<use" not in svg
    assert svg.count("fill=") <= 4 and "gradient" not in svg.lower() and "href" not in svg.lower().replace("xmlns:xlink", "")


def test_the_pngs_and_the_favicon_have_the_right_sizes():
    assert png_size((STATIC / "rex-web-32.png").read_bytes()) == (32, 32)
    assert png_size((STATIC / "rex-web-128.png").read_bytes()) == (128, 128)
    ico = (STATIC / "favicon.ico").read_bytes()
    reserved, kind, count = struct.unpack("<HHH", ico[:6])
    assert (reserved, kind) == (0, 1) and count >= 2
    sizes = sorted(ico[6 + 16 * i] or 256 for i in range(count))
    assert 16 in sizes and 32 in sizes


def png_pixels(data):
    """(header, raw scanlines): the same picture compares equal whatever zlib build compressed it."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, header, idat = 8, b"", b""
    while pos < len(data):
        size, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + size]
        header, idat = (body, idat) if kind == b"IHDR" else (header, idat + body if kind == b"IDAT" else idat)
        pos += 12 + size
    return header, zlib.decompress(idat)


def ico_pixels(data):
    count = struct.unpack("<H", data[4:6])[0]
    out = []
    for i in range(count):
        entry = data[6 + 16 * i:22 + 16 * i]
        size, offset = struct.unpack("<I", entry[8:12])[0], struct.unpack("<I", entry[12:16])[0]
        out.append((entry[:8], png_pixels(data[offset:offset + size])))
    return out


def test_the_script_reproduces_the_committed_files_exactly(tmp_path):
    """The drawing is compared byte for byte (svg) or pixel for pixel (png, ico): the compressed bytes of a PNG
    differ between zlib builds (Windows zlib-ng vs Linux zlib), the picture does not."""
    load().write_all(tmp_path)
    for name in ("rex-web.svg", "rex-web-32.png", "rex-web-128.png", "favicon.ico"):
        want, have = (tmp_path / name).read_bytes(), (STATIC / name).read_bytes()
        if name.endswith(".svg"):                       # a checkout may have changed the line endings
            want, have = want.replace(b"\r\n", b"\n"), have.replace(b"\r\n", b"\n")
        elif name.endswith(".png"):
            want, have = png_pixels(want), png_pixels(have)
        elif name.endswith(".ico"):
            want, have = ico_pixels(want), ico_pixels(have)
        assert want == have, name


def test_the_icon_has_transparent_corners_and_a_filled_body():
    mod = load()
    px = mod.render(64)
    assert px[0][3] == 0 and px[63][3] == 0                      # top-left, top-right corner: transparent
    assert sum(1 for p in px if p[3] > 0) > 64 * 64 * 0.2
