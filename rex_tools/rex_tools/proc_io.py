# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Output of a local command: capped reading of the two pipes and decoding (moved out of ``bash.py``, step 7i).

Each stream keeps at most ``MAX_STREAM_BYTES`` (the first bytes); the rest is still read and thrown away, so the
child never blocks on a full pipe and memory stays bounded (``yes`` for a minute cannot eat the disk or RAM). The
text then carries a marker with the number of dropped bytes. Raw terminal escapes (OSC 52 clipboard write, ``ESC c``
reset, C1 controls, bidi controls) are removed from what the model and the terminal get; TAB and LF stay.
"""

from __future__ import annotations

import os
import re
import threading
import time
from typing import Any

from rexlib.proc import popen_group_kwargs

from rexlib.privilege import refuse_spawn
from .winjob import _CREATE_SUSPENDED, _WinJob

MAX_STREAM_BYTES = 4 * 1024 * 1024

_CONTROLS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


def _decode(data: bytes, encoding: str | None = None) -> str:
    """Bytes from the command as text, like text=True did (locale encoding unless given, universal newlines);
    control characters other than TAB and LF are removed."""
    import locale
    enc = encoding or locale.getpreferredencoding(False) or "utf-8"
    try:
        text = data.decode(enc, errors="replace")
    except LookupError:
        text = data.decode("utf-8", errors="replace")
    return _CONTROLS.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))


class _PipeReader:
    """Reads a process's stdout and stderr on two daemon threads until the pipes close (output capped)."""

    def __init__(self, proc: Any, encoding: str | None, limit: int = MAX_STREAM_BYTES) -> None:
        self.encoding, self.limit = encoding, limit
        self.chunks: dict[str, list[bytes]] = {"out": [], "err": []}
        self.kept = {"out": 0, "err": 0}
        self.dropped = {"out": 0, "err": 0}
        self.lock = threading.Lock()
        self.threads = [threading.Thread(target=self._read, args=(s, k), daemon=True)
                        for s, k in ((proc.stdout, "out"), (proc.stderr, "err"))]
        for t in self.threads:
            t.start()

    def _keep(self, key: str, data: bytes) -> None:
        with self.lock:
            room = max(0, self.limit - self.kept[key])
            if room:
                self.chunks[key].append(data[:room])
                self.kept[key] += min(room, len(data))
            self.dropped[key] += max(0, len(data) - room)

    def _read(self, stream: Any, key: str) -> None:
        try:
            while True:
                data = stream.read1(65536) if hasattr(stream, "read1") else stream.read(65536)
                if not data:
                    break
                self._keep(key, data)
        except (OSError, ValueError):
            pass

    def collected(self) -> tuple[str, str]:
        with self.lock:
            texts = []
            for key in ("out", "err"):
                text = _decode(b"".join(self.chunks[key]), self.encoding)
                if self.dropped[key]:
                    text += f"\n[... {self.dropped[key]} bytes of output dropped]"
                texts.append(text)
            return texts[0], texts[1]

    def drain(self, seconds: float) -> tuple[str, str]:
        """Wait up to ``seconds`` for the pipes to close; then the output so far."""
        end = time.monotonic() + seconds
        for t in self.threads:
            t.join(max(0.0, end - time.monotonic()))
        return self.collected()


def _start_tree(argv: list[str] | str, cwd: Any, env: dict[str, str]) -> tuple[Any, Any]:
    """Start ``argv`` in its own process group (on Windows inside a kill-on-close job); (process, job or None)."""
    import subprocess
    refuse_spawn()  # never started by an elevated process
    kw = popen_group_kwargs()
    job = _WinJob.create() if os.name == "nt" else None
    if job is not None:
        kw["creationflags"] = kw.get("creationflags", 0) | _CREATE_SUSPENDED
    try:
        proc = subprocess.Popen(argv, shell=False, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
        if job is not None:
            job.adopt(proc)  # assigns, then resumes: every child the command starts is in the job
    except BaseException:
        if job is not None:
            job.close()
        raise
    return proc, job
