# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
"""Terminal renderer for agent output (stdlib only).

Everything that comes from the model or a tool goes through :class:`TerminalText` before it reaches the
terminal: escape sequences (cursor moves, scroll regions, mode switches, title changes) and control
characters are removed, a bare carriage return becomes a newline, and a sequence split across two stream
chunks is held until it is complete. Only the renderer's own colour codes reach the terminal, always closed.
"""

from __future__ import annotations

import json
import sys
import textwrap  # noqa: F401 - kept for callers that import it from here
from typing import Any

from . import ansi
from ..guard.engine import configured_engine, engine_name

ESC = "\x1b"
BEL = "\x07"
# Introducers of string sequences (OSC, DCS, SOS, PM, APC): they run until BEL or ESC backslash.
_STRING_INTRO = "]PX^_"
# Longest incomplete escape sequence held between chunks; anything longer is dropped as garbage.
MAX_PENDING = 4096


def _escape_end(data: str, i: int) -> int | None:
    """Index just after the escape sequence that starts at ``data[i]`` (ESC), or None when it is incomplete."""
    if i + 1 >= len(data):
        return None
    kind = data[i + 1]
    if kind == "[":
        return _csi_end(data, i + 2)
    if kind in _STRING_INTRO:
        return _string_end(data, i + 2)
    return _nf_end(data, i + 1)


def _csi_end(data: str, j: int) -> int | None:
    """CSI body from ``j``: parameters 0x30-0x3F, intermediates 0x20-0x2F, final byte 0x40-0x7E."""
    while j < len(data):
        c = ord(data[j])
        if 0x40 <= c <= 0x7E:
            return j + 1
        if not 0x20 <= c <= 0x3F:
            return j  # malformed: drop what was read, the odd character takes the normal path
        j += 1
    return None


def _string_end(data: str, j: int) -> int | None:
    """String sequence body (OSC, DCS, SOS, PM, APC) from ``j``: runs until BEL or ESC backslash."""
    n = len(data)
    while j < n:
        if data[j] == BEL:
            return j + 1
        if data[j] == ESC:
            if j + 1 >= n:
                return None
            if data[j + 1] == "\\":
                return j + 2
        j += 1
    return None


def _nf_end(data: str, j: int) -> int | None:
    """ESC c, ESC 7, nF sequences (ESC ( B) from ``j``: intermediates 0x20-0x2F, then one final character."""
    n = len(data)
    while j < n and 0x20 <= ord(data[j]) <= 0x2F:
        j += 1
    if j >= n:
        return None
    return j + 1


def _keep(ch: str) -> bool:
    code = ord(ch)
    return ch in "\n\t" or not (code < 32 or 0x7F <= code <= 0x9F)


class TerminalText:
    """Turns model / tool text into text that is safe to write to a terminal, chunk by chunk.

    ``feed`` may hold back the tail of a chunk (an escape sequence or a CR split across chunks);
    ``flush`` returns what is held (an incomplete escape sequence is dropped, a held CR is a newline).
    """

    def __init__(self) -> None:
        self._pending = ""

    def feed(self, text: str) -> str:
        data = self._pending + text
        self._pending = ""
        out: list[str] = []
        i, n = 0, len(data)
        while i < n:
            ch = data[i]
            if ch == ESC:
                end = _escape_end(data, i)
                if end is None:
                    if n - i <= MAX_PENDING:
                        self._pending = data[i:]
                    break
                i = end
                continue
            if ch == "\r":
                if i + 1 >= n:
                    self._pending = "\r"
                    break
                if data[i + 1] != "\n":
                    out.append("\n")  # a bare CR would make the next text overwrite this line
                i += 1
                continue
            if _keep(ch):
                out.append(ch)
            i += 1
        return "".join(out)

    def flush(self) -> str:
        held, self._pending = self._pending, ""
        return "\n" if held == "\r" else ""


def terminal_safe(text: Any) -> str:
    """One complete piece of model / tool text, made safe for the terminal."""
    clean = TerminalText()
    return clean.feed(str(text)) + clean.flush()


class Renderer:
    def __init__(self, stream: Any = None, verbose: bool = False):
        self.stream = stream or sys.stdout
        self.verbose = verbose
        self.saw_tokens = False
        self.at_line_start = True
        self._text = TerminalText()

    def _write(self, text: str) -> None:
        if not text:
            return
        self.stream.write(text)
        self.stream.flush()
        self.at_line_start = text.endswith("\n")

    def _nl(self) -> None:
        self._write(self._text.flush())
        if not self.at_line_start:
            self._write("\n")

    def end_line(self) -> None:
        """Leave the terminal clean: held text out, attributes reset, cursor at the start of a line.

        Called before anything else uses the terminal (a tool, a permission question, the prompt, exit).
        """
        self._nl()
        if ansi.COLOR and self.saw_tokens:
            self.stream.write(ansi.RESET)
            self.stream.flush()

    def info(self, msg: str) -> None:
        self._nl()
        self._write(ansi.gray(msg) + "\n")

    def error(self, msg: str) -> None:
        self._nl()
        self._write(ansi.red(f"error: {terminal_safe(msg)}") + "\n")

    def warn(self, msg: str) -> None:
        self._nl()
        self._write(ansi.yellow(f"warn: {terminal_safe(msg)}") + "\n")

    def on_token(self, token: str) -> None:
        if not token:
            return
        self.saw_tokens = True
        self._write(self._text.feed(str(token)))

    def on_tool_start(self, name: str, args: dict[str, Any]) -> None:
        self.end_line()
        summary = terminal_safe(self._tool_summary(name, args))
        self._write(ansi.cyan(f"• {terminal_safe(name)}") + ansi.gray(f" {summary}") + "\n")

    def on_tool_end(self, result: Any) -> None:
        # tool results can be noisy; show short status
        ok = getattr(result, "success", False)
        err = getattr(result, "error", None)
        if ok:
            if self.verbose:
                data = getattr(result, "result", None)
                try:
                    txt = json.dumps(data, ensure_ascii=False)
                except Exception:
                    txt = str(data)
                txt = terminal_safe(txt)
                txt = txt[:500] + ("..." if len(txt) > 500 else "")
                self._write(ansi.gray(f"  └ ok: {txt}") + "\n")
        else:
            msg = terminal_safe(err) if err else "failed"
            hint = ""
            low = msg.lower()
            eng = engine_name(configured_engine())
            if "permission denied while trying to connect to the docker api" in low:
                hint = f" (hint: {eng} group/newgrp, then restart rex; /local on is unguarded mode (no container))"
            elif "unable to find image 'ai-rex-guard:latest'" in low:
                hint = f" (hint: {eng} build -t ai-rex-guard:latest <ai-rex checkout>, then restart rex; /local on is unguarded mode (no container))"
            elif "path traversal attempt" in low:
                hint = " (hint: guard path policy; use a workspace path; /local on is unguarded mode (no container))"
            msg = msg[:300] + ("..." if len(msg) > 300 else "")
            self._write(ansi.red(f"  └ {msg}{hint}") + "\n")

    def final(self, response: str | None) -> None:
        if response and not self.saw_tokens:
            self._nl()
            self._write(terminal_safe(response).rstrip() + "\n")
        else:
            self.end_line()

    def _tool_summary(self, name: str, args: dict[str, Any]) -> str:
        a = {k: v for k, v in args.items() if not k.startswith("_")}
        if name == "bash":
            cmd = str(a.get("command", ""))
            cmd = " ".join(cmd.split())
            return cmd[:120]
        if name == "fileops":
            op = a.get("operation", "")
            path = a.get("path", "")
            return f"{op} {path}".strip()[:120]
        try:
            s = json.dumps(a, ensure_ascii=False)
        except Exception:
            s = str(a)
        return s[:120]
