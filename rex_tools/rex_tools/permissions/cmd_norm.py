# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
r"""Command normaliser (security step 7c): a command text -> the commands it would run, and why it is opaque.

:func:`normalise` lexes the text as POSIX shell, cmd.exe and PowerShell (the gate does not know which runs it) and
returns every :class:`Invocation` in command position, quotes, escapes, ``.exe``, case, path and ``${IFS}`` removed,
after wrappers (``sudo env nice timeout xargs busybox command exec`` ...): ``r\m``, ``'r'm`` and ``s^hut^down`` give
the head ``shutdown``, ``grep shutdown x`` stays a ``grep``. Indirect texts (``bash -c``, ``cmd /c``, ``powershell
-Command|-EncodedCommand``, ``ssh host X``, ``echo X | sh``, substitutions, interpreter literals) are followed up to
``MAX_NEST_DEPTH``; what cannot be resolved goes to ``Normalised.opaque``. Pure, stdlib only, not wired yet
(7d-7f). Fail closed: internal errors are raised, never turned into "looks clean".
"""

from __future__ import annotations

import base64
import fnmatch
import re
from collections import deque
from dataclasses import dataclass, field

from .bash_parse import PREFIX_SCAN_CHARS, _substitution_bodies, join_continuations, too_complex
from .bash_words import (
    _ASSIGN, _INTERPRETERS, _RESERVED, _WRAPPER_POSITIONALS, _WRAPPERS, MAX_NEST_DEPTH, _inner_commands,
    _reads_stdin_code, _skip_wrapper_options, quote_mask,
)
from .cmd_norm_win import (
    PS_ALIASES, Word, clean_head, cmd_inner, cmd_skip, expand_env, lex, powershell_inner, ps_skip, schtasks_text,
    split_parts, ssh_texts, start_process_text, wsl_text,
)

FAMILIES = ("posix", "cmd", "ps")
MAX_TEXTS = 200  # distinct texts followed per command; more is "too complex"
MAX_HOPS = 16  # wrapper hops per part (``sudo env nice ...``); MAX_CALLS per command; more is "too complex"
MAX_CALLS = 256
MAX_OBF = 64  # quotes / escapes in one command word before it is "too complex"
# Heads a glob command word (``/sbin/shutd*wn``) is matched against; the hard-deny tables of 7d extend this.
KNOWN_HEADS = ("shutdown", "poweroff", "reboot", "halt", "telinit", "init", "systemctl", "loginctl", "logout",
               "logoff", "tsdiscon", "pkill", "killall", "taskkill", "stop-computer", "restart-computer",
               "suspend-computer", "stop-process", "psshutdown", "rundll32", "wmic", "wsl", "osascript", "pmset",
               "sudo", "su", "doas", "runas", "pkexec", "gsudo", "run0")
_INNER_DIALECT = {"powershell": ("ps",), "pwsh": ("ps",), "start-process": ("ps",), "cmd": ("cmd",),
                  "schtasks": ("cmd",), "wsl": ("posix",), "ssh": ("posix",),
                  "scp": ("posix",), "sftp": ("posix",)}  # others: the dialect of the caller
_VARCH = {"posix": "$", "cmd": "%!", "ps": "$"}
_OBF = {"posix": "'\"\\", "cmd": "\"^", "ps": "'\"`"}
_WINPATH = re.compile(r"""^["']?(?:[A-Za-z]:|\\\\|%\w+%|\$env:\w+|\.{1,2}\\)""")
_REDIR = re.compile(r"^(?:\d*|&)(<<<|<<|>>|>&|<&|>\||<>|>|<)(.*)$", re.S)
_FREE_BRACE = re.compile(r"(?<!\S)\{([^{},\s]*+,[^{}\s]*+)\}(?!\S)")
_GLUED_BRACE = re.compile(r"\{([^{},\s]*+,[^{}\s]*+)\}")
_MAGIC = re.compile(r"[*?\[]|\{[^{}\s]*(?:,|\.\.)[^{}\s]*\}")  # a glob or a brace group (7p)
_STDIN_READERS = {"at", "batch", "invoke-expression"}
_CODE_HEAD = re.compile(r"^(?:python[\d.]*|pypy3?|perl|ruby|node|nodejs|php|lua|bun|deno|rscript|osascript)$")
_CODE_FLAGS = {"-c", "-e", "-E", "-r", "-pe", "-ne", "--eval", "--command"}
_PROC_API = re.compile(r"os\.system|subprocess|os\.exec|os\.spawn|os\.kill|pty\.spawn|ctypes|\bsystem\s*\(|"
                       r"\bexec\s*\(|spawn|child_process|Runtime\.exec|popen|\bfork|\bqx\b", re.I)
_LITERAL = re.compile(r"\"((?:[^\"\\\n]|\\.){1,400})\"|'((?:[^'\\\n]|\\.){1,400})'")


@dataclass(frozen=True)
class Invocation:
    """One command in command position. ``head`` is the cleaned name (basename, case folded, no ``.exe``)."""

    head: str
    args: tuple[str, ...]  # words after the head, quotes and escapes removed
    family: str  # "posix" | "cmd" | "ps"
    depth: int  # nesting level: 0 = the command itself, +1 per sh -c / cmd /c / decoded text
    raw: str  # the source text it came from (for messages)
    bare: tuple[bool, ...] = field(default=(), compare=False)  # POSIX only, one per arg: an unquoted glob / brace (7p)

    @property
    def low(self) -> tuple[str, ...]:
        return tuple(a.casefold() for a in self.args)


@dataclass
class Normalised:
    calls: list[Invocation]
    opaque: list[str]  # reasons, see the module docstring
    texts: list[str]  # every text seen (outer, nested, decoded, interpreter code) for the API-name sweep
    assigns: bool = False  # a ``NAME=value`` prefix was seen
    writes: list[str] = field(default_factory=list)  # targets of ``>``, ``>>``, ``&>`` redirections
    reads: list[str] = field(default_factory=list)  # targets of ``<`` input redirections (7o)


def _unsingle(text: str) -> str:
    """``text`` without single-quoted spans (``echo '$(x)'`` is harmless); an open quote runs to the end."""
    out: list[str] = []
    dq, i, n = False, 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\" and i + 1 < n:
            out.append(text[i:i + 2])
            i += 2
            continue
        if c == '"':
            dq = not dq
        if c == "'" and not dq:
            i = n if text.find("'", i + 1) < 0 else text.find("'", i + 1) + 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _prep(text: str) -> str:
    """POSIX pre-pass: line continuations, ``${IFS}`` -> space, ``$@ $*`` -> nothing, ``${x}`` -> ``$x``, a free-standing
    ``{a,b}`` -> words; a glued group (``{re,}boot``) is not expanded, its braces become \x01 \x02 (opaque as a command word)."""
    text = join_continuations(text)
    text = re.sub(r"\$\{IFS[^}]{0,8}\}|\$IFS\b", " ", text)
    text = re.sub(r"\$\{[@*]\}|\$[@*]", "", text)
    text = re.sub(r"\$\{(\w{1,64})\}", r"$\1", text)
    text = _FREE_BRACE.sub(lambda m: m.group(1).replace(",", " "), text)
    return _GLUED_BRACE.sub("\x01\\1\x02", text)


def _bare_magic(raw: str) -> bool:
    """A word the shell would expand: an unquoted ``* ? [`` or brace group (a glued ``{a,b}`` was marked by ``_prep``)."""
    return "\x02" in raw or bool(_MAGIC.search(quote_mask(raw)))


def _unglue(word: str) -> str:
    return word.replace("\x01", "").replace("\x02", "")


def _cmd_cut(word: Word) -> tuple[Word, str]:
    """cmd.exe ends the command word at the first ``/``: (word before it, the ``/...`` tail); paths are not cut."""
    clean, raw = word
    k = clean.find("/")
    if k < 1 or raw[:1] in ("'", '"') or clean[0] == "." or clean[1:2] == ":":
        return word, ""
    return (clean[:k], raw), clean[k:]


def _strip_redirects(words: list[Word], fam: str, out_io: tuple[list[str], list[str]]) -> tuple[list[Word], str | None]:
    """Words without redirections (and their targets); the target of ``<<<`` is returned as the herestring,
    the targets of output redirections are appended to ``out_io[0]`` (writes), those of ``<`` to ``out_io[1]`` (reads)."""
    writes, reads = out_io
    out: list[Word] = []
    here: str | None = None
    k = 0
    while k < len(words):
        raw = words[k][1]
        k += 1
        m = None if raw[:1] in ("'", '"') else _REDIR.match(raw)
        if not m:
            out.append(words[k - 1])
            continue
        rest = m.group(2)
        if not rest and k < len(words):
            target, k = words[k][0], k + 1
        else:
            target = lex(rest, fam)[0][0] if rest.strip() else ""
        here = target if m.group(1) == "<<<" else here
        if m.group(1) in (">", ">>", ">|", ">&", "<>") and target and target != "-" and not target.isdigit():
            writes.append(target)
        if m.group(1) in ("<", "<>") and target and target != "-":
            reads.append(target)
    return out, here


def _obfuscated(raw: str, fam: str, called: bool) -> bool:
    """A command word that holds a quote or an escape (``r\\m``, ``'r'm``) and is not a plain path."""
    if not any(c in raw for c in _OBF[fam]) or _WINPATH.match(raw):
        return False
    quoted = len(raw) > 2 and raw[0] == raw[-1] and raw[0] in "'\"" and raw.count(raw[0]) == 2
    return not (quoted and (called or "/" in raw or "\\" in raw))


def _plain_args(inv: Invocation) -> str:
    return " ".join(a for a in inv.args if not a.startswith("-"))


def _is_decoder(inv: Invocation) -> bool:
    low = inv.low
    return (inv.head in ("rev", "tr") or (inv.head == "base64" and any(a in ("-d", "--decode", "-D") for a in low))
            or (inv.head == "xxd" and "-r" in low) or (inv.head == "openssl" and "-d" in low))


def _b64_text(inv: Invocation) -> str:
    s = _plain_args(inv).replace(" ", "")
    try:
        return base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-8")
    except ValueError:
        return ""


def _dialect_texts(inv: Invocation) -> tuple[list[str], list[str]]:
    """(texts, opaque reasons) of the forms that run another command line, besides the POSIX ones."""
    h, a = inv.head, list(inv.args)
    if h in ("powershell", "pwsh"):
        return powershell_inner(a)
    if h == "cmd":
        return [cmd_inner(a) or ""], []
    simple = {"wsl": wsl_text, "schtasks": schtasks_text, "start-process": start_process_text}
    if h in simple:
        return [simple[h](a)], []
    if h in ("ssh", "scp", "sftp"):
        return ssh_texts(a, h != "ssh"), []
    if h == "alias":
        return [x.partition("=")[2] for x in a if "=" in x], []
    if h in ("eval", "iex", "invoke-expression"):
        return [" ".join(a)], ["eval"]
    return ([], ["source"]) if h in ("source", ".") else ([], [])


class _Walk:
    """Work queue over the texts of one command; each distinct (text, dialects) is processed once."""

    def __init__(self, families: tuple[str, ...], known: tuple[str, ...]) -> None:
        self.out = Normalised([], [], [])
        self.seen: set[tuple[str, tuple[str, ...]]] = set()
        self.queue: deque[tuple[str, int, tuple[str, ...]]] = deque()
        self.fams, self.known = families, known

    def flag(self, reason: str) -> None:
        if reason not in self.out.opaque:
            self.out.opaque.append(reason)

    def push(self, text: str, depth: int, fams: tuple[str, ...] | None = None) -> None:
        """Queue ``text``; it is lexed as ``fams`` dialects (default: those of the text being processed)."""
        fams = fams or self.fams
        if not text.strip() or (text, fams) in self.seen:
            return
        if depth > MAX_NEST_DEPTH:
            self.flag("too deep")
        elif len(self.seen) >= MAX_TEXTS:
            self.flag("too complex")
        else:
            self.seen.add((text, fams))
            self.queue.append((text, depth, fams))

    def run(self, command: str, fams: tuple[str, ...]) -> None:
        self.push(command, 0, fams)
        while self.queue:
            text, depth, self.fams = self.queue.popleft()
            self.text(text, depth)

    def text(self, text: str, depth: int) -> None:
        self.out.texts.append(text)
        bare = _unsingle(text)
        for needle, reason in (("$(", "substitution $(...)"), ("`", "backticks"), ("<(", "process substitution"),
                               (">(", "process substitution")):
            if needle in bare:
                self.flag(reason)
        for body in _substitution_bodies(text):
            self.push(body, depth + 1)
        for fam in self.fams:
            self.family(text, fam, depth)

    def family(self, text: str, fam: str, depth: int) -> None:
        parts = split_parts(_prep(text) if fam == "posix" else text, fam)
        assigns: dict[str, str] = {}
        finals: list[Invocation | None] = []
        for k, (part, _sep) in enumerate(parts):
            words, here = _strip_redirects(lex(part, fam), fam, (self.out.writes, self.out.reads))
            inv = self.command(words, fam, depth, assigns, here)
            finals.append(inv)
            self.out.assigns = self.out.assigns or bool(assigns)
            if k and parts[k - 1][1] == "|" and inv is not None:
                prev2 = finals[k - 2] if k > 1 and parts[k - 2][1] == "|" else None
                self.pipe(inv, finals[k - 1], prev2)

    def pipe(self, cur: Invocation, prev: Invocation | None, prev2: Invocation | None) -> None:
        """``echo X | sh``, ``echo B64 | base64 -d | sh``, ``rev | sh``: what the pipe feeds to a stdin reader."""
        if prev is None or not (cur.head in _STDIN_READERS or _reads_stdin_code([cur.head, *cur.args])):
            return
        if prev.head in ("echo", "printf"):
            self.push(_plain_args(prev), cur.depth + 1)
        elif _is_decoder(prev):
            self.flag("decode pipe to shell")
            if prev2 is not None and prev2.head in ("echo", "printf") and prev.head == "base64":
                self.push(_b64_text(prev2), cur.depth + 1)

    def prefix(self, words: list[Word], i: int, fam: str, assigns: dict[str, str]) -> tuple[int, bool]:
        """Skip assignments, keywords and call operators from ``words[i]``: (index of the command, ``&`` seen)."""
        if fam == "cmd":
            return i + cmd_skip(words[i:]), False
        if fam == "ps":
            k, called = ps_skip(words[i:])
            return i + k, called
        while i < len(words):
            w = words[i][0]
            if _ASSIGN.match(w):
                assigns[w.partition("=")[0]] = w.partition("=")[2]
                i += 1
            elif w in _RESERVED:
                i += 2 if w == "function" else 1
            else:
                break
        return i, False

    def heads(self, word: Word, fam: str, assigns: dict[str, str], called: bool) -> list[str]:
        """Cleaned head(s) of a command word, flagging what cannot be resolved; a glob adds the known heads it matches."""
        clean, raw = word
        if "\x01" in clean:
            self.flag("brace expansion")
            clean = _unglue(clean)
        text = expand_env(clean)
        name = clean_head(clean)
        name = PS_ALIASES.get(name, name) if fam == "ps" else name
        if _obfuscated(raw, fam, called):
            self.flag("obfuscated command word")
            if sum(map(raw.count, _OBF[fam])) > MAX_OBF:
                self.flag("too complex")  # a command word with hundreds of quotes or escapes
        if any(c in text for c in _VARCH[fam]):
            self.flag("variable command word")
            m = re.fullmatch(r"\$(\w+)", clean) if fam == "posix" else None
            value = assigns.get(m.group(1), "").split() if m else []
            return [clean_head(value[0])] if value else []
        if any(c in clean for c in "*?[") and clean not in ("[", "[[", "?"):
            self.flag("glob command word")
            literal = len(re.sub(r"[*?\[\]]", "", name))
            return [name] + ([h for h in self.known if fnmatch.fnmatchcase(h, name)] if literal >= 3 else [])
        return [name] if name else []

    def command(self, words: list[Word], fam: str, depth: int, assigns: dict[str, str], here: str | None) -> Invocation | None:
        """Record the invocations of one part (through wrappers); returns the last head reached, or None."""
        last: Invocation | None = None
        i, called = self.prefix(words, 0, fam, assigns)
        if called and i >= len(words):  # PowerShell ``&(expression)``: the command word is computed
            self.flag("call operator expression")
        hops = 0
        texts = tuple(_unglue(w[0]) for w in words) if any("\x01" in w[0] for w in words) else tuple(w[0] for w in words)
        while i < len(words):
            hops += 1
            if hops > MAX_HOPS or len(self.out.calls) >= MAX_CALLS:
                self.flag("too complex")
                break
            word, tail = _cmd_cut(words[i]) if fam == "cmd" else (words[i], "")
            heads = self.heads(word, fam, assigns, called)
            if tail and heads:
                heads += [h for h in (clean_head(words[i][0]),) if h and h not in heads]
            if not heads:
                break
            args = ((tail,) if tail else ()) + texts[i + 1:]
            raw = _unglue(" ".join(w[1] for w in words[i:]))
            bare = tuple(_bare_magic(w[1]) for w in words[i + 1:]) if fam == "posix" else ()
            invs = [Invocation(h, args, fam, depth, raw, bare) for h in heads]
            self.out.calls.extend(invs)
            last = invs[0]
            for inv in invs:
                self.inner(inv, here)
            nxt = self.after_wrapper(last, words, i)
            if nxt is None:
                break
            i, called = self.prefix(words, nxt, fam, assigns)
        return last

    def after_wrapper(self, inv: Invocation, words: list[Word], i: int) -> int | None:
        """Index of the command a wrapper runs (options and positionals skipped), or None if ``inv`` is no wrapper."""
        name = inv.head
        if name not in _WRAPPERS:
            return None
        clean = [w[0] for w in words]
        j, restart = _skip_wrapper_options(name, clean, i + 1)
        if restart is not None:
            self.push(" ".join(restart[0]), inv.depth + 1)
            return None
        if name == "command" and any(c in ("-v", "-V") for c in clean[i + 1:j]):
            return None
        j += _WRAPPER_POSITIONALS.get(name, 0)
        while name == "env" and j < len(clean) and _ASSIGN.match(clean[j]):
            j += 1
        return j

    def inner(self, inv: Invocation, here: str | None) -> None:
        """Queue the texts ``inv`` runs (``sh -c``, ``cmd /c``, ``powershell -c``, ...), flag opaque forms."""
        d = inv.depth + 1
        for text in _inner_commands([inv.head, *inv.args]):
            self.push(text, d, ("posix",))
        texts, reasons = _dialect_texts(inv)
        for text in texts:
            self.push(text, d, _INNER_DIALECT.get(inv.head))
        for reason in reasons:
            self.flag(reason)
        self.code(inv, d)
        if here is not None and (inv.head in _INTERPRETERS or inv.head in _STDIN_READERS):
            self.push(here, d)

    def code(self, inv: Invocation, d: int) -> None:
        """``python -c CODE`` and friends: the code joins the sweep texts; process APIs make it opaque."""
        if not _CODE_HEAD.match(inv.head):
            return
        for k, arg in enumerate(inv.args[:-1]):
            if arg in _CODE_FLAGS:
                code = inv.args[k + 1]
                self.out.texts.append(code)
                if _PROC_API.search(code):
                    self.flag("interpreter code")
                    for lit in _LITERAL.findall(code)[:32]:
                        self.push(lit[0] or lit[1], d, FAMILIES)


def normalise(command: str, families: tuple[str, ...] = FAMILIES, known: tuple[str, ...] = KNOWN_HEADS) -> Normalised:
    """Everything ``command`` would run, with obfuscation removed, plus the reasons it is opaque.

    ``families`` are the dialects the command text is lexed as: the one of the shell that runs it (all three when it
    is not known); an explicit ``cmd /c`` or ``powershell -c`` switches dialect for its text. Raises ``TypeError`` for a non-string; any other internal error also propagates (callers fail closed)."""
    if not isinstance(command, str):
        raise TypeError("command must be a string")
    walk = _Walk(families, known)
    if too_complex(command):
        walk.flag("too complex")
        command = command[:PREFIX_SCAN_CHARS]
    walk.run(command, families)
    return walk.out
