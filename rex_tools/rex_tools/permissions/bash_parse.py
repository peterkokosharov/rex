# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

r"""Bash command scanning for the permission rules (moved out of ``rules.py``, cleanup plan step 9).

:func:`scan_bash` splits a command line into simple parts (quote aware, failing closed on anything unclear);
:func:`allow_blocker` is the whitelist that decides whether a command may be auto-allowed at all;
:func:`deny_subjects` lists the normalised forms deny and ask rules are matched against.

Bash DENY is best effort: compound commands are split on ``&&``, ``||``, ``;``, ``|``, ``&`` and newlines (quote
aware, plus a quote-blind split); command substitutions, ``sh -c``, ``eval``, ``xargs``, ``find -exec`` and similar
are checked too; deny and ask rules see every part normalised (``NAME=value`` prefixes, wrappers such as
``sudo``/``env``/``timeout`` stripped, ``/bin/rm`` -> ``rm``, simple expansions). A command over 16 KB, with more
than 256 parts, more than 32 substitutions or substitutions nested deeper than 8 is "too complex to check" (see
:func:`too_complex`). It does not stop code run by an interpreter (``python -c``, ``perl -e``, ``node -e``) or
obfuscated shell. ``rules`` re-exports every name. Pure stdlib, no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .git_opts import config_injection, is_git, strip_git_options  # noqa: F401
from .bash_words import (
    MAX_NEST_DEPTH, _ASSIGN, _INTERPRETERS, _basename, _herestring, _inner_commands, _reads_stdin_code,
    _strip_wrappers, _words, quote_mask,
)


@dataclass
class BashScan:
    """Result of :func:`scan_bash`.

    ``parts``: the command split into simple parts (comments removed).
    ``seps``: for each part, the separator before it (``""`` for the first,
    else ``;``, ``&&``, ``||``, ``|``, ``&`` or ``\\n``).
    ``substitution``: ``$(``, backticks, ``<(``, ``>(`` seen outside single quotes.
    ``unparseable``: a quote is left open, a heredoc is not terminated, or a
    part cannot be split into words; the command is never auto-allowed.
    ``heredocs``: heredoc bodies (kept out of ``parts``). ``$(`` or a backtick
    anywhere in a body counts as substitution, whatever the quoting. ``$[``
    (old arithmetic) counts as substitution too.
    ``commented``: an unquoted ``#`` comment was dropped; bash and the scanner
    may disagree on where it starts (``$[ 1 #]``), so never auto-allowed.
    """

    parts: list[str]
    seps: list[str]
    substitution: bool = False
    unparseable: bool = False
    heredocs: list[str] = field(default_factory=list)
    commented: bool = False


def join_continuations(command: str) -> str:
    """Remove backslash-newline line continuations (``r\\<newline>m`` is ``rm``)."""
    return re.sub(r"\\\r?\n", "", command)


def scan_bash(command: str) -> BashScan:
    """Split a command line into parts, failing closed on anything unclear.

    Splits on ``&&``, ``||``, ``;``, ``|``, ``&`` and newlines outside quotes;
    an ``&`` or ``|`` that belongs to a redirect (``&>``, ``>&``, ``2>&1``,
    ``<&``, ``>|``) does not split. Understands ``'...'``, ``"..."``,
    ``$'...'`` (backslash escapes inside), backslash escapes, line
    continuations and unquoted ``#`` comments (to the end of the line).
    """
    return _Scanner(command).run()


class _Scanner:
    """One left-to-right pass of :func:`scan_bash`; each ``_on_*`` method consumes one construct."""

    def __init__(self, command: str) -> None:
        self.command = command
        self.n = len(command)
        self.i = 0
        self.parts: list[str] = []
        self.seps: list[str] = []
        self.buf: list[str] = []
        self.sep = ""
        self.subst = False
        self.quote = ""
        self.pending: list[tuple[str, bool]] = []  # heredocs waiting for the end of the line
        self.heredocs: list[str] = []
        self.broken = False
        self.commented = False

    def run(self) -> BashScan:
        import shlex

        # No global pre-join of backslash-newline: it is only a continuation when
        # the backslash is unquoted (or in double quotes), unescaped and not in a
        # comment, which only this scanner knows.
        while self.i < self.n:
            self._step(self.command[self.i])
        unparseable = bool(self.quote) or self.broken or bool(self.pending)
        self._flush("")
        if any("$(" in body or "`" in body for body in self.heredocs):
            self.subst = True
        for part in self.parts:
            try:
                shlex.split(part, comments=False, posix=True)
            except ValueError:
                unparseable = True
        return BashScan(self.parts, self.seps, self.subst, unparseable, self.heredocs, self.commented)

    def _flush(self, next_sep: str) -> None:
        s = "".join(self.buf).strip()
        if s:
            self.parts.append(s)
            self.seps.append(self.sep)
        self.sep = next_sep if (s or not self.parts) else _stronger(self.sep, next_sep)
        self.buf.clear()

    def _step(self, c: str) -> None:
        if self.quote == "'":
            self._on_single_quoted(c)
        elif self.quote == "$'":
            self._on_ansi_quoted(c)
        elif c == "\\" and self.i + 1 < self.n:
            self._on_backslash()
        else:
            if c == "`" or self.command.startswith(("$(", "$["), self.i):
                self.subst = True
            if self.quote == '"':
                self._on_double_quoted(c)
            else:
                self._on_unquoted(c)

    def _on_single_quoted(self, c: str) -> None:
        self.buf.append(c)
        if c == "'":
            self.quote = ""
        self.i += 1

    def _on_ansi_quoted(self, c: str) -> None:
        if c == "\\" and self.i + 1 < self.n:
            self.buf.append(self.command[self.i:self.i + 2])
            self.i += 2
            return
        self._on_single_quoted(c)

    def _on_double_quoted(self, c: str) -> None:
        self.buf.append(c)
        if c == '"':
            self.quote = ""
        self.i += 1

    def _on_backslash(self) -> None:
        # Unquoted or in double quotes: backslash-newline is a line
        # continuation and disappears; any other escaped char is kept.
        if self.command.startswith("\\\n", self.i):
            self.i += 2
        elif self.command.startswith("\\\r\n", self.i):
            self.i += 3
        else:
            self.buf.append(self.command[self.i:self.i + 2])
            self.i += 2

    def _on_unquoted(self, c: str) -> None:
        command, i = self.command, self.i
        if c == "#" and (not self.buf or self.buf[-1] in (" ", "\t")):
            self.commented = True
            j = command.find("\n", i)
            self.i = self.n if j < 0 else j  # comment: skip to the newline (which still splits)
        elif command.startswith("$'", i):
            self.quote = "$'"
            self.buf.append("$'")
            self.i += 2
        elif command.startswith("<<<", i):
            self.buf.append("<<<")
            self.i += 3
        elif command.startswith("<<", i):
            self._on_heredoc_start()
        elif c in "\r\n" and self.pending:
            self._on_heredoc_bodies()
        else:
            self._on_token(c)
            self.i += 1

    def _on_heredoc_start(self) -> None:
        command, n = self.command, self.n
        j = self.i + 2
        strip_tabs = j < n and command[j] == "-"
        j += 1 if strip_tabs else 0
        while j < n and command[j] in " \t":
            j += 1
        k = j
        while k < n and command[k] not in " \t\r\n;|&<>()":
            k += 1
        delim = command[j:k].replace("'", "").replace('"', "").replace("\\", "")
        if delim:
            self.pending.append((delim, strip_tabs))
        else:
            self.broken = True
        self.buf.append(command[self.i:k])
        self.i = k

    def _on_heredoc_bodies(self) -> None:
        self._flush("\n")
        pos = self.i + (2 if self.command.startswith("\r\n", self.i) else 1)
        for delim, strip_tabs in self.pending:
            pos, found, body = self._read_heredoc(pos, delim, strip_tabs)
            self.broken = self.broken or not found
            self.heredocs.append("\n".join(body))
        self.pending.clear()
        self.i = pos

    def _read_heredoc(self, pos: int, delim: str, strip_tabs: bool) -> tuple[int, bool, list[str]]:
        """Body lines from ``pos`` up to the ``delim`` line: (position after it, delimiter found, lines)."""
        command, n = self.command, self.n
        body: list[str] = []
        while pos < n:
            end = command.find("\n", pos)
            line = command[pos:n if end < 0 else end]
            pos = n if end < 0 else end + 1
            check = line.rstrip("\r")
            if (check.lstrip("\t") if strip_tabs else check) == delim:
                return pos, True, body
            body.append(line)
        return pos, False, body

    def _on_token(self, c: str) -> None:
        command, i, buf = self.command, self.i, self.buf
        if c in "'\"":
            self.quote = c
            buf.append(c)
        elif command.startswith(("<(", ">("), i):
            self.subst = True
            buf.append(c)
        elif command.startswith(("&&", "||"), i):
            self._flush(command[i:i + 2])
            self.i += 1
        elif c == "&" and (command.startswith("&>", i) or (buf and buf[-1] in ("<", ">"))):
            buf.append(c)  # redirect: &> file, >&2, 2>&1, <&3 - not a separator
        elif c == "|" and buf and buf[-1] == ">":
            buf.append(c)  # >| file (clobber) - not a pipe
        elif c in ";|&\n\r":
            self._flush("\n" if c in "\r\n" else c)
        else:
            buf.append(c)


def _stronger(a: str, b: str) -> str:
    """Separator kept when empty parts sit between two separators (``a |& b``)."""
    return a if a == "|" else b


def split_bash(command: str) -> tuple[list[str], bool]:
    """Split a command line into parts. Returns (parts, has_substitution).

    See :func:`scan_bash` for the rules; ``has_substitution`` is true for
    ``$(``, backticks, ``<(``, ``>(`` outside single quotes.
    """
    scan = scan_bash(command)
    return scan.parts, scan.substitution


def _quote_blind_parts(command: str) -> list[str]:
    """Deny pass only: split on separators ignoring every quote and comment.

    Both the raw text and the text with backslash-newlines joined are split,
    so neither reading of an ambiguous continuation hides a part.
    """
    out: list[str] = []
    for text in (command, join_continuations(command)):
        for p in re.split(r"&&|\|\||[;|&\n\r]", text):
            p = p.strip()
            if p and p not in out:
                out.append(p)
    return out


_DYNAMIC_WORDS = ("eval", "xargs")
_REDIRECT_WORD = re.compile(r"^\d*[<>]|^&>")
_NULL_REDIRECT = re.compile(r"(?:&>|>>?) ?/dev/null")


def _hides(words: list[str]) -> bool:
    """A redirection first (``>f cmd`` hides cmd). A lone ``&>/dev/null`` tail (``echo x &>/dev/null`` after the
    quote-blind split) hides nothing."""
    return bool(words) and bool(_REDIRECT_WORD.match(words[0])) and not _NULL_REDIRECT.fullmatch(" ".join(words))


def dynamic_command_word(command: str, subjects: list[str] | None = None) -> bool:
    """True if some command in ``command`` runs a word that is not known before run time.

    Heuristic over :func:`deny_subjects` (wrappers, reserved words, grouping, ``sh -c``
    bodies and substitution bodies already unpacked): the command word of a subject
    contains ``$`` or a backtick, a glob character (``* ? [``), starts with a redirection
    (``>f cmd`` hides ``cmd``), or is ``eval`` / ``xargs``; ``case`` heads and patterns are skipped. ``echo $(pwd)`` is not dynamic:
    only the command word matters, not the arguments. Too deep nesting counts as dynamic."""
    too_deep = False
    if subjects is None:
        subjects, too_deep = deny_subjects(command)
    if too_deep:
        return True
    for subject in subjects:
        raw = _words(subject)
        if _hides(raw):
            return True
        if raw[:1] == ["case"]:
            raw = raw[3:]  # `case WORD in`: WORD is data, not a command
        words = _strip_wrappers(raw)
        while len(words) > 1 and words[0].endswith(")") and not any(c in words[0] for c in "$`"):
            words = _strip_wrappers(words[1:])  # case pattern `x)` / `*)` before the command
        word = words[0] if words else ""
        if word and (any(c in word for c in "$`*?[") or _hides(words) or _basename(word) in _DYNAMIC_WORDS):
            return True
    return False


MAX_BODIES = 32
MAX_SUBST_DEPTH = 8
MAX_COMMAND_CHARS = 16 * 1024
MAX_PARTS = 256
# A too-complex command is checked against deny rules on this prefix only.
PREFIX_SCAN_CHARS = 4096


def _substitutions(command: str, limit: int = MAX_BODIES) -> tuple[list[str], int, int]:
    """Substitution bodies, ignoring quoting: (first ``limit`` bodies, count, max depth).

    ``$(...)``, ``<(...)``, ``>(...)`` and backticks, at any nesting level, in
    order of their start; one linear pass. Quotes are deliberately not
    honoured: a body inside single quotes is harmless but checking it too
    only makes deny stricter.
    """
    spans: list[tuple[int, int]] = []
    stack: list[tuple[int, bool]] = []  # (body start, is a substitution)
    depth = max_depth = 0
    tick: int | None = None
    i, n = 0, len(command)
    while i < n:
        if command.startswith(("$(", "<(", ">("), i):
            stack.append((i + 2, True))
            depth += 1
            max_depth = max(max_depth, depth)
            i += 2
            continue
        c = command[i]
        if c == "(":
            stack.append((i + 1, False))
        elif c == ")" and stack:
            start, sub = stack.pop()
            if sub:
                spans.append((start, i))
                depth -= 1
        elif c == "`":
            if tick is None:
                tick = i + 1
            else:
                spans.append((tick, i))
                tick = None
        i += 1
    spans.extend((start, n) for start, sub in stack if sub)  # unclosed: to the end
    if tick is not None:
        spans.append((tick, n))
    spans.sort()
    bodies: list[str] = []
    for start, end in spans:
        if len(bodies) >= limit:
            break
        if command[start:end].strip():
            bodies.append(command[start:end])
    return bodies, len(spans), max_depth


def _substitution_bodies(command: str) -> list[str]:
    """The first :data:`MAX_BODIES` substitution bodies (see :func:`_substitutions`)."""
    return _substitutions(command)[0]


def too_complex(command: str) -> str:
    """Why ``command`` is too complex to check (then it is never auto-allowed), or ``""``.

    Cheap, linear checks only; :meth:`PermissionRules.evaluate` runs them
    before any full scan. Separators are counted quote-blind (over-counting
    only makes the limit stricter).
    """
    if len(command) > MAX_COMMAND_CHARS:
        return f"longer than {MAX_COMMAND_CHARS // 1024} KB"
    if len(re.findall(r"&&|\|\||[;|&\n\r]", command)) + 1 > MAX_PARTS:
        return f"more than {MAX_PARTS} parts"
    _, count, depth = _substitutions(command, limit=0)
    if count > MAX_BODIES:
        return f"more than {MAX_BODIES} substitutions"
    if depth > MAX_SUBST_DEPTH:
        return f"substitutions nested deeper than {MAX_SUBST_DEPTH}"
    return ""


def _expand_variants(part: str, assigns: dict[str, str]) -> list[str]:
    """Deny pass: forms of ``part`` with simple shell expansions applied.

    ``$IFS`` -> space, ``$NAME`` of earlier ``NAME=value`` parts, brace lists
    ``{a,b}`` -> ``a b``, function headers and grouping characters removed.
    """
    text = re.sub(r"\$\{IFS\}|\$IFS\b", " ", part)
    for name, value in assigns.items():
        text = re.sub(r"\$\{" + re.escape(name) + r"\}|\$" + re.escape(name) + r"\b",
                      value.replace("\\", r"\\"), text)  # literal: only "\" is special in a repl
    text = re.sub(r"\{([^{},\s]*+,[^{}\s]*+)\}", lambda m: m.group(1).replace(",", " "), text)  # possessive: linear
    text = re.sub(r"(?<![\w.:-])[\w.:-]+\s*\(\s*\)", " ", text)  # NOSONAR starts at a word start
    text = re.sub(r"(?<!\$)[(){}]", " ", text)
    return [text] if text != part else []


def deny_subjects(command: str) -> tuple[list[str], bool]:
    """Subjects used for deny (and ask) matching; returns (subjects, too_deep).

    Best effort, never a boundary. For every part (quote-aware split plus a
    quote-blind split): the part with whitespace squeezed, and the part with
    leading ``NAME=value`` words, reserved words / grouping tokens and
    wrappers stripped and the command word reduced to its basename
    (``sudo /bin/rm -rf /`` -> ``rm -rf /``), also after simple expansions
    (``$IFS``, earlier ``x=...`` assignments, ``{a,b}``). The bodies of
    command substitutions (any nesting level) and the commands run by
    ``sh -c``, ``su -c``, ``env -S``, ``eval``, ``xargs``, ``find -exec``,
    ``cmd /c``, a herestring or ``echo ... |`` fed to a shell are checked the
    same way; that nesting is followed up to :data:`MAX_NEST_DEPTH` levels,
    deeper nesting sets ``too_deep`` (the caller then never auto-allows).
    """
    seen: dict[str, None] = {}  # ordered set: membership must stay O(1)
    too_deep = False

    def walk(command: str, depth: int) -> None:
        nonlocal too_deep
        nested: list[str] = []
        for text in [command] + _substitution_bodies(command):
            _collect_subjects(text, seen, nested)
        if nested and depth >= MAX_NEST_DEPTH:
            too_deep = True
            return
        for text in dict.fromkeys(nested):
            walk(text, depth + 1)

    walk(command, 0)
    return list(seen), too_deep


def _add_subject(seen: dict[str, None], text: str) -> None:
    text = text.strip()
    if text:
        seen.setdefault(text, None)


def _collect_subjects(text: str, seen: dict[str, None], nested: list[str]) -> None:
    """One level of :func:`deny_subjects`: add the subjects of ``text`` to ``seen``, the texts it runs to ``nested``."""
    scan = scan_bash(text)
    _collect_part_subjects(scan, seen, nested)
    nested.extend(scan.heredocs)  # deny only: a body may be fed to a shell
    for part in scan.parts + _quote_blind_parts(text):
        _add_subject(seen, " ".join(part.split()))
        for variant in (part, part.replace("'", "").replace('"', "")):
            raw = _words(variant)
            words = _strip_wrappers(raw)
            _add_subject(seen, " ".join(words))
            nested.extend(_inner_commands(raw) + _inner_commands(words))


def _collect_part_subjects(scan: BashScan, seen: dict[str, None], nested: list[str]) -> None:
    """Per part, in order: assignments, code fed to an interpreter, expanded variants."""
    assigns: dict[str, str] = {}
    prev_words: list[str] = []
    for idx, part in enumerate(scan.parts):
        words = _words(part)
        if words and all(_ASSIGN.match(w) for w in words):
            for w in words:
                name, _, value = w.partition("=")
                assigns[name] = value
        stripped = _strip_wrappers(words)
        nested.extend(_fed_code(part, stripped, scan.seps[idx], prev_words))
        prev_words = stripped
        for variant in _expand_variants(part, assigns):
            words_v = _strip_wrappers(_words(variant))
            _add_subject(seen, " ".join(words_v))
            nested.extend(_inner_commands(words_v))


def _fed_code(part: str, stripped: list[str], sep: str, prev_words: list[str]) -> list[str]:
    """Code an interpreter part reads: its herestring, or the ``echo`` / ``printf`` text piped into it."""
    out: list[str] = []
    here = _herestring(part)
    if here and stripped and _basename(stripped[0]) in _INTERPRETERS:
        out.append(here)
    if sep == "|" and _reads_stdin_code(stripped) and prev_words and prev_words[0] in ("echo", "printf"):
        out.append(" ".join(w for w in prev_words[1:] if not w.startswith("-")))
    return out



def _deny_parts(command: str) -> list[str]:
    return deny_subjects(command)[0]
