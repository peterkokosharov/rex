# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Step 7i: the output cap, the marker and the removal of terminal escapes in local command output."""
from __future__ import annotations

import io
import sys

from rex_tools.proc_io import MAX_STREAM_BYTES, _decode, _PipeReader
from rex_tools.bash import run_tree


class _Proc:
    def __init__(self, out: bytes, err: bytes = b"") -> None:
        self.stdout, self.stderr = io.BytesIO(out), io.BytesIO(err)


def test_stream_is_capped_and_the_rest_counted():
    reader = _PipeReader(_Proc(b"a" * 1000, b"b" * 10), "utf-8", limit=100)
    out, err = reader.drain(5)
    assert out.startswith("a" * 100) and "a" * 101 not in out
    assert "[... 900 bytes of output dropped]" in out
    assert err == "b" * 10  # a small stream carries no marker


def test_cap_default_is_four_mib():
    assert MAX_STREAM_BYTES == 4 * 1024 * 1024


def test_terminal_escapes_are_removed_text_stays():
    raw = b"hi\x1b]52;c;aGk=\x07\x1bc\xc2\x9b31m\xe2\x80\xaeok\ttab\nline\r\n"
    text = _decode(raw, "utf-8")
    assert text == "hi]52;c;aGk=c31mok\ttab\nline\n"
    assert not [c for c in text if ord(c) < 32 and c not in "\n\t"]


def test_real_command_output_over_cap_returns_with_marker(tmp_path):
    code = "import sys; sys.stdout.write('x' * 6000000)"
    rc, out, err, ended = run_tree([sys.executable, "-c", code], cwd=tmp_path, env=None, timeout=60)
    assert rc == 0 and not ended
    assert len(out) < MAX_STREAM_BYTES + 100 and "bytes of output dropped]" in out
