# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Tool-call markup written as text: leak detection, the display filter and the stream guard.

Moved out of ``loop.py`` unchanged (cleanup plan step 8); ``loop`` re-exports every name.
"""

from __future__ import annotations

import json
import re

# A final answer that is really a tool call written as text (the call was lost on the way): call markup that starts
# a line outside ``` code blocks AND runs to the end of the reply (the reply's tail, or all of it), like the
# gateway's rule. Markup quoted inline, in a code block, or followed by more prose (explaining the protocol) is not
# a leak.
_LEAK_START = re.compile(r'^[ \t]*(?:\{\s*"tool_calls"|\{\s*"tool_use"|<invoke[\s>]|<function_calls>|<tool_use>)',
                         re.MULTILINE)
_FENCE_BLOCK = re.compile(r"^[ \t]*```.*?(?:^[ \t]*```[^\n]*$|\Z)", re.MULTILINE | re.DOTALL)


def _markup_tail(tail: str) -> bool:
    """True when ``tail`` (text from a markup start to the end of the reply) is markup only."""
    tail = tail.strip()
    if tail.startswith("{"):
        try:
            _value, end = json.JSONDecoder().raw_decode(tail)
            return not tail[end:].strip()
        except json.JSONDecodeError:
            pass  # broken or cut-off JSON: judged by how it ends, like XML
    last = tail.splitlines()[-1].strip() if tail else ""
    return last.endswith((">", "}", "]")) or last.startswith(("<", "{", "}", "]", '"'))


def leaked_tool_call(text: str) -> bool:
    if not text:
        return False
    plain = _FENCE_BLOCK.sub("\n[code block]\n", text)
    return any(_markup_tail(plain[m.start():]) for m in _LEAK_START.finditer(plain))


_CALL_TAG = re.compile(r"</?(?:[A-Za-z][\w-]*:)?(?:function_calls|invoke|parameter|tool_use|tool_call)\b[^>]*>")
_CALL_BLOCK_TAG = re.compile(r"<(/?)(?:[A-Za-z][\w-]*:)?(?:function_calls|invoke)\b[^>]*>")


class MarkupFilter:
    """Drops native tool-call XML (function_calls / invoke / parameter, with or without a namespace prefix) from text
    shown to the user, line by line. Fenced code blocks (```) are passed through untouched, and only markup that starts
    a line is dropped, so inline `code` and prose that merely mentions a tag stay. Blank lines left next to dropped
    markup are collapsed. Only the DISPLAY goes through this; the model's history keeps the original text."""

    def __init__(self) -> None:
        self.in_fence = False
        self.depth = 0  # inside a call block: open function_calls/invoke minus closed
        self.last_blank = True
        self.dropped = False  # something was dropped since the last kept non-blank line

    @property
    def in_block(self) -> bool:
        return self.depth > 0 and not self.in_fence

    def passthrough(self, head: str) -> None:
        """A line that starts with ``head`` was streamed as it is: only keep the fence state right."""
        if head.lstrip().startswith("```"):
            self.in_fence = not self.in_fence
        self.last_blank = False
        self.dropped = False

    def line(self, line: str) -> str:
        stripped = line.strip()
        if stripped.startswith("```"):
            self.in_fence = not self.in_fence
            self.last_blank = self.dropped = False
            return line
        if self.in_fence:
            return line
        if self.depth > 0 or _CALL_TAG.match(stripped):
            for m in _CALL_BLOCK_TAG.finditer(line):
                self.depth += -1 if m.group(1) else 1
            self.depth = max(self.depth, 0)
            self.dropped = True
            return ""
        if not stripped:
            if self.dropped and self.last_blank:
                return ""
            self.last_blank = True
            return line
        self.last_blank = self.dropped = False
        return line

    def text(self, text: str) -> str:
        return "".join(self.line(ln) for ln in text.splitlines(keepends=True))


def strip_call_markup(text: str) -> str:
    """``text`` without tool-call markup blocks (see MarkupFilter): what the user is shown and what goes to files."""
    return MarkupFilter().text(text) if text else text


class StreamGuard:
    """Streams answer text line by line, holding a line that starts with ``{`` or ``<`` until it is complete.

    A complete line that opens a tool call written as text blocks the rest of the reply; ``finish`` then
    releases the held text only when the whole reply turned out not to be a leaked call.
    """

    def __init__(self) -> None:
        self.buf = ""
        self.mid_line = False  # part of the current line was already emitted
        self.blocked = False
        self.filt = MarkupFilter()
        self.raw_rest = ""

    def feed(self, text: str) -> str:
        self.buf += text
        out: list[str] = []
        while self.buf and not self.blocked:
            nl = self.buf.find("\n")
            if self.mid_line:
                if nl < 0:
                    out.append(self.buf)
                    self.buf = ""
                    break
                out.append(self.buf[:nl + 1])
                self.buf = self.buf[nl + 1:]
                self.mid_line = False
                continue
            head = self.buf.lstrip(" \t")
            if not head:
                break  # only blanks so far
            if head[0] in "{<":
                if nl < 0:
                    break  # wait for the whole line
                line = self.buf[:nl + 1]
                if _LEAK_START.match(line):
                    self.blocked = True
                    break
                out.append(line)
                self.buf = self.buf[nl + 1:]
                continue
            if nl < 0:
                out.append(self.buf)
                self.buf = ""
                self.mid_line = True
                break
            out.append(self.buf[:nl + 1])
            self.buf = self.buf[nl + 1:]
        return "".join(out)

    def finish(self, leaked: bool) -> str:
        rest, self.buf = self.buf, ""
        self.raw_rest = rest  # unfiltered, for the caller's give-up path
        return "" if leaked else self.filt.text(rest)
