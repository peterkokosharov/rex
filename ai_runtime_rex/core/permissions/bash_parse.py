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

from .git_opts import config_injection, strip_git_options  # noqa: F401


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


def quote_mask(part: str) -> str:
    """``part`` with every quoted or escaped character replaced by ``\\x01``.

    Same length as ``part``; what is left visible is unquoted shell syntax.
    """
    out: list[str] = []
    quote = ""
    i, n = 0, len(part)
    while i < n:
        c = part[i]
        if quote:
            if c == "\\" and quote in ('"', "$'") and i + 1 < n:
                out.append("\x01\x01")
                i += 2
                continue
            if c == "'" and quote in ("'", "$'") or c == '"' and quote == '"':
                quote = ""
            out.append("\x01")
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append("\x01\x01")
            i += 2
            continue
        if part.startswith("$'", i):
            quote = "$'"
            out.append("\x01\x01")
            i += 2
            continue
        if c in "'\"":
            quote = c
            out.append("\x01")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


MAX_NEST_DEPTH = 8
_SHELLS = {"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh", "fish", "csh", "tcsh"}
# Programs that run code they read from stdin or an argument.
_INTERPRETERS = _SHELLS | {
    "busybox", "python", "python2", "python3", "pypy", "pypy3", "perl", "ruby", "node", "nodejs", "deno", "bun",
    "php", "lua", "tclsh", "wish", "Rscript", "pwsh", "powershell", "osascript", "cmd", "cmd.exe",
}
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")  # NOSONAR ASCII on purpose: Python's \w also matches non-ASCII
# Shell reserved words and grouping tokens (only meaningful as the first word).
_RESERVED = {"{", "}", "(", ")", "!", "if", "then", "elif", "else", "fi", "while", "until", "do",
             "done", "case", "esac", "function", "time", "coproc", "select", "[[", "]]"}
_FUNC_DEF = re.compile(r"^[\w.:-]+\(\)\{?$")
# Wrappers that run the rest of the line as a command, with the options of
# each that take a separate argument (so the argument is skipped too).
_WRAPPERS: dict[str, set[str]] = {
    "env": {"-u", "--unset", "-C", "--chdir"},
    "command": set(),
    "builtin": set(),
    "exec": {"-a"},
    "nohup": set(),
    "time": {"-f", "--format", "-o", "--output"},
    "sudo": {"-u", "--user", "-g", "--group", "-C", "--close-from", "-D", "--chdir",
             "-h", "--host", "-p", "--prompt", "-r", "--role", "-t", "--type", "-U", "--other-user"},
    "doas": {"-u", "-C"},
    "nice": {"-n", "--adjustment"},
    "ionice": {"-c", "--class", "-n", "--classdata", "-p", "--pid", "-P", "--pgid", "-u", "--uid"},
    "timeout": {"-s", "--signal", "-k", "--kill-after"},
    "stdbuf": {"-i", "--input", "-o", "--output", "-e", "--error"},
    "chrt": {"-T", "--sched-runtime", "-P", "--sched-period", "-D", "--sched-deadline"},
    "taskset": set(),
    "setsid": set(),
    "busybox": set(),
    "watch": {"-n", "--interval", "-q", "--equexit"},
    "flock": {"-w", "--wait", "--timeout", "-E", "--conflict-exit-code", "-c", "--command"},
    "chroot": {"--userspec", "--groups"},
    "unshare": {"-S", "--setuid", "-G", "--setgid", "-R", "--root", "-w", "--wd"},
    "nsenter": {"-t", "--target", "-S", "--setuid", "-G", "--setgid"},
    "runuser": {"-u", "--user", "-g", "--group", "-G", "--supp-group", "-c", "--command"},
    "systemd-run": {"-p", "--property", "-u", "--unit", "-E", "--setenv", "--uid", "--gid", "-M",
                    "--machine", "--description", "--slice", "-H", "--host", "--working-directory",
                    "--nice"},
}
# Wrappers with positional arguments before the command (timeout DURATION,
# chrt PRIORITY, taskset MASK, flock LOCKFILE, chroot NEWROOT).
_WRAPPER_POSITIONALS = {"timeout": 1, "chrt": 1, "taskset": 1, "flock": 1, "chroot": 1}
# Programs whose -c / --command option value is a shell command.
_DASH_C = {"su", "script", "runuser", "flock"}
_XARGS_ARG_OPTS = {"-I", "-n", "-P", "-d", "-L", "-s", "-E", "-a", "--max-args", "--max-procs",
                   "--delimiter", "--max-lines", "--max-chars", "--eof", "--arg-file", "--replace"}
_SHELL_ARG_OPTS = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}


def _basename(word: str) -> str:
    """The program name of a command word: the last path part; ``git.exe``, ``GIT`` and ``C:/Git/cmd/Git.EXE``
    come back as ``git`` (Windows runs them all as git) for every program the rules know (git, shells,
    interpreters, wrappers); other names are left as they are."""
    word = word.replace("\\", "/")
    name = word.rsplit("/", 1)[-1] if "/" in word.rstrip("/") else word
    canon = name.lower()
    for ext in _PROGRAM_EXTENSIONS:
        canon = canon.removesuffix(ext)
    return _KNOWN_PROGRAMS.get(canon, name)


def _words(part: str) -> list[str]:
    """Shell words of one command part (quotes removed); whitespace split if shlex fails."""
    import shlex
    try:
        return shlex.split(part, comments=False, posix=True)
    except ValueError:
        return part.split()


def _env_split(opt: str, words: list[str], i: int) -> tuple[list[str], int] | None:
    """``env -S 'cmd args'``: the value is itself a command line. Returns (words, i) or None."""
    if opt in ("-S", "--split-string"):
        if i < len(words):
            return _words(words[i]) + words[i + 1:], 0
        return [], 0
    if opt.startswith("--split-string="):
        return _words(opt.split("=", 1)[1]) + words[i:], 0
    if opt.startswith("-S") and len(opt) > 2:
        return _words(opt[2:]) + words[i:], 0
    return None


def _skip_wrapper_options(name: str, words: list[str], i: int) -> tuple[int, tuple[list[str], int] | None]:
    """Skip the options of wrapper ``name`` from ``words[i]``: (next index, ``env -S`` restart or None)."""
    arg_opts = _WRAPPERS[name]
    n = len(words)
    while i < n and words[i].startswith("-") and words[i] != "-":
        opt = words[i]
        i += 1
        if opt == "--":
            break
        if name == "env":
            restart = _env_split(opt, words, i)
            if restart is not None:
                return i, restart
        if opt in arg_opts and "=" not in opt:
            i += 1  # option argument
    return i, None


def _strip_wrappers(words: list[str]) -> list[str]:
    """Drop leading ``NAME=value`` words, reserved words / grouping tokens and
    wrapper commands (``sudo``, ``env``, ``timeout`` ...)."""
    i, n = 0, len(words)
    while i < n:
        w = words[i]
        if _ASSIGN.match(w) or w in _RESERVED or _FUNC_DEF.match(w):
            i += 2 if w == "function" else 1  # `function NAME`: the name too
            continue
        name = _basename(w)
        if name not in _WRAPPERS:
            break
        i, restart = _skip_wrapper_options(name, words, i + 1)
        if restart is not None:
            words, i = restart
            n = len(words)
            continue
        i += _WRAPPER_POSITIONALS.get(name, 0)
    out = words[i:]
    if out and any(ch in out[0] for ch in " \t\n"):
        out = _words(" ".join(out))  # watch 'rm -rf /': one word holding a command line
    return strip_git_options([_basename(out[0])] + out[1:]) if out else out


_DYNAMIC_WORDS = ("eval", "xargs")
_PROGRAM_EXTENSIONS = (".exe", ".cmd", ".bat", ".com")
# lower-case, extension-less name -> the name the rules use (``GIT`` and ``git.exe`` are ``git``)
_KNOWN_PROGRAMS = {n.removesuffix(".exe").lower(): n.removesuffix(".exe")
                   for n in {"git", *_INTERPRETERS, *_WRAPPERS, *_DASH_C, *_DYNAMIC_WORDS}}
_REDIRECT_WORD = re.compile(r"^\d*[<>]|^&>")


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
        if raw and _REDIRECT_WORD.match(raw[0]):
            return True
        if raw[:1] == ["case"]:
            raw = raw[3:]  # `case WORD in`: WORD is data, not a command
        words = _strip_wrappers(raw)
        while len(words) > 1 and words[0].endswith(")") and not any(c in words[0] for c in "$`"):
            words = _strip_wrappers(words[1:])  # case pattern `x)` / `*)` before the command
        word = words[0] if words else ""
        if word and (any(c in word for c in "$`*?[") or _REDIRECT_WORD.match(word)
                     or _basename(word) in _DYNAMIC_WORDS):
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


def _shell_c_arg(words: list[str]) -> str | None:
    """The command string of ``bash [options] -c [--] 'cmd'``, or None."""
    k, has_c = 1, False
    while k < len(words):
        w = words[k]
        if w == "--":
            k += 1
            break
        if w in _SHELL_ARG_OPTS:
            k += 2
            continue
        if w.startswith("--"):
            k += 1
            continue
        if len(w) > 1 and w[0] in "-+":
            if w[0] == "-" and "c" in w[1:]:
                has_c = True
            k += 1
            continue
        break
    if has_c and k < len(words):
        return words[k]
    return None


def _dash_c_value(words: list[str]) -> str | None:
    """Value of ``-c`` / ``--command`` (also ``-qc``, ``--command=``) anywhere in ``words``."""
    for k, w in enumerate(words[1:], 1):
        if w.startswith("--command="):
            return w.split("=", 1)[1]
        if w == "--command" or (w.startswith("-") and not w.startswith("--") and w.endswith("c")):
            return words[k + 1] if k + 1 < len(words) else None
    return None


def _cmd_c_text(words: list[str]) -> str | None:
    """``cmd /c rest`` (also ``//c``, ``/k``): the rest of the line, or None."""
    for k, w in enumerate(words[1:], 1):
        if w.lower() in ("/c", "//c", "/k", "//k"):
            return " ".join(words[k + 1:])
    return None


def _xargs_text(words: list[str]) -> str | None:
    """The command ``xargs [options]`` runs, or None."""
    k = 1
    while k < len(words) and words[k].startswith("-"):
        opt = words[k]
        k += 1
        if opt == "--":
            break
        if opt in _XARGS_ARG_OPTS:
            k += 1
    return " ".join(words[k:]) if k < len(words) else None


def _find_exec_texts(words: list[str]) -> list[str]:
    """The commands of every ``-exec`` / ``-execdir`` / ``-ok`` / ``-okdir`` of a ``find``."""
    out: list[str] = []
    k = 0
    while k < len(words):
        if words[k] in ("-exec", "-execdir", "-ok", "-okdir"):
            end = k + 1
            while end < len(words) and words[end] not in (";", "+", "\\;"):
                end += 1
            if end > k + 1:
                out.append(" ".join(words[k + 1:end]))
            k = end
        k += 1
    return out


def _inner_commands(words: list[str]) -> list[str]:
    """Command texts a part runs indirectly: ``sh -c``, ``su -c``, ``eval``,
    ``xargs``, ``find -exec``, ``cmd /c``."""
    if not words:
        return []
    head = _basename(words[0])
    text: str | None = None
    if head in _SHELLS:
        text = _shell_c_arg(words)
    elif head in _DASH_C:
        text = _dash_c_value(words)
    elif head.lower() in ("cmd", "cmd.exe"):
        text = _cmd_c_text(words)
    elif head == "eval":
        text = " ".join(words[1:])
    elif head == "xargs":
        text = _xargs_text(words)
    inner = [] if text is None else [text]
    if head == "find" or "find" in words:
        inner.extend(_find_exec_texts(words))
    return [t for t in inner if t.strip()]


def _herestring(part: str) -> str | None:
    """The word after an unquoted ``<<<``, quotes removed, or None."""
    mask = quote_mask(part)
    k = mask.find("<<<")
    if k < 0:
        return None
    rest = part[k + 3:].lstrip()
    words = _words(rest)
    return words[0] if words else None


def _reads_stdin_code(words: list[str]) -> bool:
    """An interpreter with no script/command argument (``sh``, ``python -``) or ``source /dev/stdin``."""
    if not words:
        return False
    head = _basename(words[0])
    if head in ("source", "."):
        return any(w in ("/dev/stdin", "-", "/proc/self/fd/0", "/dev/fd/0") for w in words[1:])
    if head not in _INTERPRETERS:
        return False
    args = [w for w in words[1:] if not (w.startswith("-") and w != "-")]
    return not args or args[0] in ("-", "/dev/stdin")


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


_SAFE_CHARS = re.compile(r"[A-Za-z0-9 _.,:=+@/'\"-]*")


def allow_blocker(command: str) -> str:
    """Why ``command`` can never be auto-allowed, or ``""`` (whitelist, not a parser).

    Only a single simple command made of safe characters is eligible: ASCII
    letters, digits, space and ``- _ . / , : = + @``, plus plain ``'`` / ``"``
    quotes around whole words. Everything else (dollar, backtick, backslash,
    ``! # % ^ * ? [ ] { } ( ) < > ; & | ~``, tab, newline, control and non-ASCII
    characters, an unbalanced quote) is never auto-allowed, so no shell syntax
    has to be understood.
    """
    if not command.strip():
        return "empty command"
    if not _SAFE_CHARS.fullmatch(command):
        return "it has characters outside the safe set"
    first = command.split()[0]
    if "=" in first or first.startswith("-"):
        # `ls=1 echo x` is an assignment followed by the next word, not `ls`.
        return "the first word is an assignment or an option"
    quote = ""
    for i, c in enumerate(command):
        if quote:
            if c == quote:
                quote = ""
                if i + 1 < len(command) and command[i + 1] != " ":
                    return "quotes must surround whole words"
        elif c in "'\"":
            if i and command[i - 1] not in " =":
                return "quotes must surround whole words"
            quote = c
    if quote:
        return "unbalanced quote"
    return ""


def _deny_parts(command: str) -> list[str]:
    return deny_subjects(command)[0]
