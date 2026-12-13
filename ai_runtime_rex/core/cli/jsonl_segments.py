# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The structure of a command text, for the one-line summary of an approval card (see ``jsonl_card``).

A command is split into COMMAND-LEVEL segments at a newline, ``;``, ``&&``, ``||`` and ``&`` that are outside quotes;
a here-doc (``<<EOF ... EOF``) body belongs to the segment that opens it, so it counts as one segment (unless it is
fed to an interpreter, see ``fed_lines``). Pipes (``|``) are counted too (``parts``) but do not split a pipeline. A
``#`` that starts a word outside quotes is a comment to the end of the line; ``<<`` inside ``$(( ))`` is not a
here-doc; ``$'...'`` honours ``\\'``. The parser is a best effort: the card never relies on it alone (the line
count of the text is shown whatever the parser decides).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HEREDOC_RE = re.compile(r"<<(-?)[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")
_TRIVIAL = frozenset({":", "true", "}", ")", "fi", "done", "esac"})
INTERPRETERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "python", "python3", "perl", "ruby", "node", "pwsh",
                          "powershell", "cmd"})
_PREFIXES = frozenset({"sudo", "env", "exec", "time", "nice", "nohup", "command"})
_WORD_START = " \t\n;&|()"


@dataclass
class Command:
    """``segments``: the non-empty command-level segments; ``parts``: segments plus pipes; ``lines`` / ``chars``:
    the size of the whole text; ``fed_lines`` / ``fed_to``: body lines of here-docs fed to an interpreter."""

    segments: list[str] = field(default_factory=list)
    parts: int = 0
    lines: int = 1
    chars: int = 0
    fed_lines: int = 0
    fed_to: str = ""


def interpreter_of(line: str) -> str:
    """The interpreter that a command line (or one of its pipe parts) runs, e.g. ``sh`` in ``cat <<EOF | sh``."""
    for part in line.split("|"):
        for word in part.split():
            name = word.rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower().removesuffix(".exe")
            if name in _PREFIXES or "=" in name:
                continue
            if name in INTERPRETERS:
                return name
            break
    return ""


def _matching(text: str, i: int, open_: str, close: str) -> int:
    """The index just after the bracket that closes the one at ``i`` (``len(text)`` when unclosed)."""
    depth = 0
    for j in range(i, len(text)):
        if text[j] == open_:
            depth += 1
        elif text[j] == close:
            depth -= 1
            if depth == 0:
                return j + 1
    return len(text)


def _ansi_end(text: str, i: int) -> int:
    """Just after the closing quote of ``$'...'`` starting at ``i`` (backslash escapes the next character)."""
    j = i + 2
    while j < len(text):
        if text[j] == "\\":
            j += 2
        elif text[j] == "'":
            return j + 1
        else:
            j += 1
    return len(text)


class _Scanner:
    def __init__(self, text: str) -> None:
        self.text, self.i, self.n = text, 0, len(text)
        self.cur: list[str] = []
        self.segs: list[str] = []
        self.pipes, self.quote = 0, ""
        self.pending: list[tuple[str, bool]] = []
        self.fed, self.fed_to = 0, ""

    def flush(self) -> None:
        piece = "".join(self.cur).strip()
        self.cur.clear()
        if piece:
            self.segs.append(piece)

    def take(self, end: int) -> None:
        self.cur.append(self.text[self.i:end])
        self.i = end

    def in_quote(self) -> None:
        ch = self.text[self.i]
        self.cur.append(ch)
        if ch == "\\" and self.quote == '"' and self.i + 1 < self.n:
            self.cur.append(self.text[self.i + 1])
            self.i += 2
            return
        self.i += 1
        if ch == self.quote:
            self.quote = ""

    def heredoc_body(self) -> None:
        """Consume here-doc body lines (after the newline at ``i``) until every pending terminator was seen."""
        interp = interpreter_of("".join(self.cur).rsplit("\n", 1)[-1])
        text, i, body = self.text, self.i + 1, 0
        while i < self.n and self.pending:
            j = text.find("\n", i)
            j = self.n if j < 0 else j
            line = text[i:j]
            self.cur.append("\n" + line)
            if line.strip("\t" if self.pending[0][1] else "") == self.pending[0][0]:
                self.pending.pop(0)
            else:
                body += 1
            i = j + 1
        self.i = i
        if interp:
            self.fed += body
            self.fed_to = self.fed_to or interp

    def substitution(self) -> bool:
        """``$( )``, a backtick pair, ``<( )`` and ``>( )`` (also inside double quotes): the inner text is a segment of
        its own; the outer text stays whole. True when one was taken."""
        text, i = self.text, self.i
        if text.startswith(("$(", "<(", ">("), i) and not text.startswith("$((", i):
            end = _matching(text, i + 1, "(", ")")
            inner = text[i + 2:end - 1]
        elif text[i] == "`":
            j = text.find("`", i + 1)
            end = self.n if j < 0 else j + 1
            inner = text[i + 1:end - 1]
        else:
            return False
        if inner.strip():
            self.segs.append(inner.strip())
        self.take(end)
        return True

    def step(self) -> None:
        text, i, ch = self.text, self.i, self.text[self.i]
        if self.quote == '"' and ch in "$`" and self.substitution():
            return
        if self.quote:
            self.in_quote()
        elif ch in "$`<>" and self.substitution():
            return
        elif ch == "$" and text.startswith("$'", i):
            self.take(_ansi_end(text, i))
        elif ch == "$" and text.startswith("$((", i):
            self.take(_matching(text, i + 1, "(", ")"))
        elif ch in "'\"":
            self.quote = ch
            self.take(i + 1)
        elif ch == "\\" and i + 1 < self.n:
            self.take(i + 2)
        elif ch == "#" and (i == 0 or text[i - 1] in _WORD_START):
            j = text.find("\n", i)
            self.i = self.n if j < 0 else j          # a comment: dropped
        elif ch == "<" and not text.startswith("<<<", i) and (m := _HEREDOC_RE.match(text, i)):
            self.pending.append((m.group(3), bool(m.group(1))))
            self.take(m.end())
        else:
            self.operator(ch)

    def operator(self, ch: str) -> None:
        text, i = self.text, self.i
        if ch == "\n":
            if self.pending:
                self.heredoc_body()
            else:
                self.i += 1
            self.flush()
        elif ch == ";" or text.startswith(("&&", "||"), i):
            self.flush()
            self.i += 1 if ch == ";" else 2
        elif ch == "&" and text[i - 1:i] not in ("<", ">") and text[i + 1:i + 2] != ">":
            self.flush()
            self.i += 1
        else:
            self.pipes += ch == "|"
            self.take(i + 1)


def analyse(text: str) -> Command:
    """The :class:`Command` structure of ``text`` (see the module docstring)."""
    sc = _Scanner(text)
    while sc.i < sc.n:
        sc.step()
    sc.flush()
    return Command(sc.segs, len(sc.segs) + sc.pipes, text.count("\n") + 1, len(text), sc.fed, sc.fed_to)


def _non_trivial(piece: str, first: str) -> bool:
    return bool(piece) and piece != first and not piece.startswith("#") and piece not in _TRIVIAL


def last_segment(cmd: Command) -> str:
    """The last non-trivial segment that differs from the first (comments and ``:`` / ``true`` / closers are
    skipped); "" when there is none."""
    first = cmd.segments[0] if cmd.segments else ""
    return next((s for s in reversed(cmd.segments) if _non_trivial(s, first)), "")


# Every separator a display (or ``str.splitlines``) breaks a line at; bash itself breaks only at \n.
LINE_BREAKS_RE = re.compile("[\n\r\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")


def last_line(text: str) -> str:
    """The last non-trivial LINE of ``text`` that differs from its first non-empty line ("" when there is none),
    breaking at every separator in ``LINE_BREAKS_RE``: independent of the segment parser."""
    lines = [ln.strip() for ln in LINE_BREAKS_RE.split(text)]
    first = next((ln for ln in lines if ln), "")
    return next((ln for ln in reversed(lines) if _non_trivial(ln, first)), "")
