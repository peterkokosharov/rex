# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Unstable (0.x): what a person must see before allowing a tool call, nothing hidden and nothing invisible.

- ``mark_invisible(text)``: every format character (Unicode category Cf: zero-width spaces and joiners, bidi
  controls, the BOM ...), U+2028 / U+2029 and the tag characters U+E0000-U+E007F become a visible ``<U+XXXX>``.
- ``visible(text)``: ``mark_invisible`` plus runs of more than ``MAX_BLANKS`` spaces or tabs shown as one marker
  (``<300 spaces>``), so a command cannot push its tail out of sight with blanks.
- ``visible_line(text)``: ``visible`` plus every line break as a marker (for the one-line summary).
- ``render_detail(detail, summary)``: the detail lines of a call, long lines wrapped (never cut), at most
  ``DETAIL_LINES`` lines shown; ``Detail.hidden_lines`` / ``hidden_chars`` say what is left out (the question then
  warns, offers ``[v] view all`` and no "always").
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

DETAIL_LINES = 20
DETAIL_WIDTH = 200
MAX_BLANKS = 8
_BREAKS = "\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029"
_BLANK_RUN = re.compile("[ \t]{%d,}" % (MAX_BLANKS + 1))


def _invisible(char: str) -> bool:
    code = ord(char)
    return unicodedata.category(char) == "Cf" or code in (0x2028, 0x2029) or 0xE0000 <= code <= 0xE007F


def mark_invisible(text: str) -> str:
    """Invisible and direction-changing characters as ``<U+XXXX>`` markers."""
    return "".join(f"<U+{ord(c):04X}>" if _invisible(c) else c for c in text)


def _blanks(match: re.Match[str]) -> str:
    run = match.group(0)
    kind = "spaces" if set(run) == {" "} else "tabs" if set(run) == {"\t"} else "blanks"
    return f"<{len(run)} {kind}>"


def visible(text: str) -> str:
    """``mark_invisible`` plus long runs of blanks as one marker."""
    return _BLANK_RUN.sub(_blanks, mark_invisible(text))


def visible_line(text: str) -> str:
    """``visible`` for a one-line text: every line break (LF, CR, VT, FF, FS/GS/RS, NEL, U+2028/U+2029) too is
    shown as ``<U+XXXX>``, so the text can never look like extra lines."""
    return "".join(f"<U+{ord(c):04X}>" if c in _BREAKS else c for c in visible(text))


@dataclass(frozen=True)
class Detail:
    """The detail of a call as shown: ``lines`` (at most ``DETAIL_LINES``), ``all_lines`` (everything, wrapped),
    and how many lines and characters are not shown."""

    lines: tuple[str, ...] = ()
    all_lines: tuple[str, ...] = ()
    hidden_lines: int = 0
    hidden_chars: int = 0


def render_detail(detail: str, summary: str, *, max_lines: int = DETAIL_LINES, width: int = DETAIL_WIDTH) -> Detail:
    """``detail`` made visible, wrapped at ``width`` and limited to ``max_lines`` (empty when it only repeats the
    summary)."""
    text = visible(detail).strip("\r\n")
    if not text.strip() or text.strip() == visible(summary).strip():
        return Detail()
    wrapped: list[str] = []
    for line in text.splitlines():
        wrapped += [line[i:i + width] for i in range(0, len(line), width)] or [""]
    hidden = wrapped[max_lines:]
    return Detail(tuple(wrapped[:max_lines]), tuple(wrapped), len(hidden), sum(len(x) for x in hidden))
