# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The web icon is our own T-rex (flat shapes), drawn and rasterised by ``scripts/make_web_icon.py`` (stdlib only)."""
import importlib.util
import struct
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


def test_the_script_reproduces_the_committed_files_exactly(tmp_path):
    load().write_all(tmp_path)
    for name in ("rex-web.svg", "rex-web-32.png", "rex-web-128.png", "favicon.ico"):
        want, have = (tmp_path / name).read_bytes(), (STATIC / name).read_bytes()
        if name.endswith(".svg"):                       # a checkout may have changed the line endings
            want, have = want.replace(b"\r\n", b"\n"), have.replace(b"\r\n", b"\n")
        assert want == have, name


def test_the_icon_has_transparent_corners_and_a_filled_body():
    mod = load()
    px = mod.render(64)
    assert px[0][3] == 0 and px[63][3] == 0                      # top-left, top-right corner: transparent
    assert sum(1 for p in px if p[3] > 0) > 64 * 64 * 0.2
