# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

r"""Configurable permission rules (allow / ask / deny) for tool calls.

Rule grammar: ``Tool(spec)`` or a bare ``Tool``. ``Tool`` is a tool name or an
fnmatch-style glob. The spec depends on the tool:

* bash       - command glob (``bash(pytest *)``)
* fileops    - ``op:path-glob`` (``fileops(write:**/.env)``), or just a path glob
* edit       - path glob (``edit(src/**)``)
* git        - ``op *`` (``git(push*)``)
* webfetch   - ``domain:host`` (suffix match) or a URL glob
* MCP tools  - no spec (``mcp__github__delete_*``)

Precedence: deny > ask > allow > allow buffer (paths, see allow_buffer.py) > mode default. ALLOW is a whitelist (local
and sandbox mode; in guard mode the container is the boundary and commands run unless a
deny/ask rule matches): a bash
command is auto-allowed by an allow rule only if it is a single simple command
made only of ASCII letters, digits, space and ``- _ . / , : = + @`` (plain
quotes only around whole words; see :func:`allow_blocker`); then the rule's
prefix match applies. Anything else (``; & | < > $ ` \ * ? ( ) { }``, newline,
non-ASCII, a command over 16 KB ...) asks at least; no shell syntax has to be
understood for ALLOW.

Bash DENY is best effort: deny and ask rules see every part of a compound command,
normalised and unwrapped (see :mod:`.bash_parse` and :func:`deny_subjects`). A
command that is "too complex to check" is decided before any full scan, never
allowed, and denied only when a deny rule hits its first 4 KB; otherwise it asks.
The Docker guard is the real boundary; use it or allow-lists for anything that
matters.

fileops ``list`` / ``glob`` / ``grep`` are also checked as a read of their
search root and of any entry below it, so a root inside a path whose reading is
denied is denied. Known limit: a search whose root is ABOVE a denied path
(``grep`` in ``.`` with ``fileops(read:secrets/**)`` denied) is not refused by
the rules; deny the search ops too, or rely on the guard.

Paths are normalised relative to the workspace before matching. Mode defaults
(see :func:`mode_default`): local mode asks for every write, exec, network and
MCP call unless an allow rule matches, whatever the config says.

Public entry point: :class:`PermissionRules` (``evaluate`` and
``add_allow_always``). Pure stdlib, no I/O except the allow-always store
(:mod:`.store`). Bash scanning lives in :mod:`.bash_parse`; both modules' names
are re-exported here, so every old ``rules.X`` import keeps working.
"""

from __future__ import annotations

import os
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .base import PermissionResult
# Re-exports: these names lived here before cleanup step 9; rules.X imports keep working.
from .bash_parse import (  # noqa: F401
    _ASSIGN, _DASH_C, _DYNAMIC_WORDS, _FUNC_DEF, _INTERPRETERS, _REDIRECT_WORD, _RESERVED, _SAFE_CHARS,
    _SHELL_ARG_OPTS, _SHELLS, _WRAPPER_POSITIONALS, _WRAPPERS, _XARGS_ARG_OPTS, MAX_BODIES, MAX_COMMAND_CHARS,
    MAX_NEST_DEPTH, MAX_PARTS, MAX_SUBST_DEPTH, PREFIX_SCAN_CHARS, BashScan, _basename, _dash_c_value,
    _deny_parts, _env_split, _expand_variants, _herestring, _inner_commands, _quote_blind_parts,
    _reads_stdin_code, _shell_c_arg, _strip_wrappers, _stronger, _substitution_bodies, _substitutions, _words,
    allow_blocker, deny_subjects, dynamic_command_word, join_continuations, quote_mask, scan_bash, split_bash,
    too_complex,
)
from .store import load_store, save_store, store_path  # noqa: F401

ALLOW = PermissionResult.ALLOW
ASK = PermissionResult.ASK
DENY = PermissionResult.DENY

KIND_READ = "read"
KIND_WRITE = "write"
KIND_EXEC = "exec"
KIND_NETWORK = "network"
KIND_MCP = "mcp"

MODE_GUARD = "guard"
MODE_SANDBOX = "sandbox"
MODE_LOCAL = "local"

_READ_FILE_OPS = {"read", "list", "glob", "grep"}
_READ_GIT_OPS = {"status", "diff", "log", "show"}
_READ_TOOLS = {"load_skill", "read_skill_file"}  # render_diagram writes files: a write
_SEARCH_FILE_OPS = {"list", "glob", "grep"}
# Stand-in for "any entry below the search root" when a search is checked
# against deny rules for reading: matches ``*`` / ``**`` but no real name.
_ANY_CHILD = "\x00"
_DECISIONS = {"allow": ALLOW, "ask": ASK, "deny": DENY}


class RuleParseError(ValueError):
    """Raised for a rule string that does not follow ``Tool(spec)``."""


# ---------------------------------------------------------------- globbing

def _glob_to_regex(glob: str, *, path: bool) -> re.Pattern[str]:
    """Translate a glob to a regex. ``path`` mode: ``*`` stops at ``/``, ``**`` crosses it."""
    out: list[str] = []
    i, n = 0, len(glob)
    while i < n:
        c = glob[i]
        if c == "*" and path and glob.startswith("**", i):
            slash = glob.startswith("**/", i)
            out.append("(?:.*/)?" if slash else ".*")
            i += 3 if slash else 2
            continue
        if c == "*":
            out.append("[^/]*" if path else ".*")
        elif c == "?":
            out.append("[^/]" if path else ".")
        elif c == "[":
            piece, i = _glob_bracket(glob, i)
            out.append(piece)
        else:
            out.append(re.escape(c))
        i += 1
    return re.compile("".join(out), re.DOTALL)


def _glob_bracket(glob: str, i: int) -> tuple[str, int]:
    """Regex for the ``[...]`` class starting at ``glob[i]`` and the index of its ``]`` (a lone ``[`` is literal)."""
    n = len(glob)
    j = i + 1
    if j < n and glob[j] in "!^":
        j += 1
    if j < n and glob[j] == "]":
        j += 1
    while j < n and glob[j] != "]":
        j += 1
    if j >= n:
        return re.escape("["), i
    body = glob[i + 1:j]
    if body[:1] in "!^":
        body = "^" + body[1:]
    body = body.replace("\\", "\\\\").replace("[", "\\[")
    return "[" + body + "]", j


def _glob_match(glob: str, text: str, *, path: bool) -> bool:
    if path and os.name == "nt":
        glob, text = glob.lower(), text.lower()
    return _glob_to_regex(glob, path=path).fullmatch(text) is not None


def _cmd_match(glob: str, text: str) -> bool:
    """Command/op match: a trailing ``" *"`` also matches the bare command."""
    if _glob_match(glob, text, path=False):
        return True
    return glob.endswith(" *") and _glob_match(glob[:-2], text, path=False)


def escape_glob(text: str) -> str:
    """Make ``text`` match itself literally in a rule spec."""
    return re.sub(r"([*?\[])", r"[\1]", text)


# ------------------------------------------------------------- path handling

_DRIVE = re.compile(r"^[A-Za-z]:/")


def _norm(path: str) -> str:
    p = path.replace("\\", "/")
    drive = ""
    if _DRIVE.match(p):
        drive, p = p[:2], p[2:]
    p = posixpath.normpath(p) if p else "."
    if p.startswith("//"):
        p = "/" + p.lstrip("/")
    return drive + p


def _is_abs(p: str) -> bool:
    return p.startswith("/") or bool(_DRIVE.match(p))


def normalize_path(path: str, workspace: str) -> str:
    """Normalise ``path`` for matching: workspace-relative posix, else absolute posix."""
    ws = _norm(workspace or ".")
    p = path.replace("\\", "/") if path else "."
    p = _norm(p if _is_abs(p) else ws.rstrip("/") + "/" + p)
    cmp_p, cmp_ws = (p.lower(), ws.lower()) if os.name == "nt" else (p, ws)
    if cmp_p == cmp_ws:
        return "."
    prefix = cmp_ws.rstrip("/") + "/"
    if cmp_p.startswith(prefix):
        return p[len(prefix):]
    return p


# --------------------------------------------------------- call description

def _fileops_op(args: dict[str, Any]) -> str:
    return str(args.get("operation") or args.get("op") or "read")


def classify(tool: str, args: dict[str, Any]) -> str:
    """Kind of a tool call: read / write / exec / network / mcp."""
    if tool.startswith("mcp__"):
        return KIND_MCP
    if tool == "bash":
        return KIND_EXEC
    if tool == "fileops":
        return KIND_READ if _fileops_op(args) in _READ_FILE_OPS else KIND_WRITE
    if tool == "git":
        return KIND_READ if str(args.get("operation", "")) in _READ_GIT_OPS else KIND_WRITE
    if tool in ("webfetch", "websearch"):
        return KIND_NETWORK
    if tool in _READ_TOOLS:
        return KIND_READ
    return KIND_WRITE  # edit and anything unknown: be conservative


def _host(url: str) -> str:
    """Host exactly as ``urlsplit`` (what webfetch connects with) sees it: lowercase, no trailing dot."""
    try:
        host = urlsplit(url.strip()).hostname or ""
    except ValueError:
        return ""
    return host.lower().rstrip(".")


def _subjects(tool: str, args: dict[str, Any], workspace: str) -> list[str]:
    """Strings a rule spec is matched against (several for compound bash)."""
    if tool == "bash":
        return split_bash(str(args.get("command", "")))[0]
    if tool == "fileops":
        # glob searches below ``root``; every other op works on ``path`` (same target as the allow buffer).
        raw = args.get("root") if _fileops_op(args) == "glob" and args.get("root") else args.get("path")
        return [f"{_fileops_op(args)}:{normalize_path(str(raw or '.'), workspace)}"]
    if tool == "edit":
        return [normalize_path(str(args.get("path") or ""), workspace)]
    if tool == "git":
        extra = args.get("message") or args.get("branch") or ""
        return [(str(args.get("operation", "")) + " " + str(extra)).strip()]
    if tool == "webfetch":
        return [str(args.get("url", ""))]
    return [""]


@dataclass(frozen=True)
class Rule:
    """One parsed rule. ``spec`` is None for a bare tool rule."""

    tool: str
    spec: str | None
    decision: PermissionResult
    text: str

    def tool_matches(self, tool: str) -> bool:
        return _glob_match(self.tool, tool, path=False)

    def matches_subject(self, tool: str, subject: str) -> bool:
        """Does this rule cover one subject string of a call to ``tool``?"""
        if not self.tool_matches(tool):
            return False
        spec = self.spec
        if spec is None:
            return True
        if tool == "bash":
            return _cmd_match(spec, subject)
        if tool == "git":
            return _cmd_match(spec, subject)
        if tool == "fileops":
            op_glob, path_glob = _split_op(spec)
            op, _, path = subject.partition(":")
            if op_glob is not None and not _glob_match(op_glob, op, path=False):
                return False
            return _path_match(path_glob, path)
        if tool == "edit":
            return _path_match(spec, subject)
        if tool == "webfetch":
            if spec.lower().startswith("domain:"):
                dom = spec[7:].strip().lower().lstrip(".")
                host = _host(subject)
                return bool(host) and (host == dom or host.endswith("." + dom)
                                       or _glob_match(dom, host, path=False))
            return _glob_match(spec, subject, path=False)
        return spec == "*"  # tools without a spec grammar


def _split_op(spec: str) -> tuple[str | None, str]:
    head, sep, tail = spec.partition(":")
    if sep and (head == "*" or re.fullmatch(r"[A-Za-z_*?|\[\]]{2,}", head)):
        return head, tail
    return None, spec


def _path_match(glob: str, path: str) -> bool:
    g = glob.replace("\\", "/")
    if g.startswith("./"):
        g = g[2:]
    return _glob_match(g, path, path=True)


def parse_rule(text: str, decision: PermissionResult | str) -> Rule:
    """Parse ``Tool(spec)`` / ``Tool`` into a :class:`Rule`."""
    if isinstance(decision, str):
        if decision not in _DECISIONS:
            raise RuleParseError(f"unknown decision {decision!r}")
        decision = _DECISIONS[decision]
    if not isinstance(text, str) or not text.strip():
        raise RuleParseError("empty rule")
    s = text.strip()  # plain parsing, linear: tool = text before the first paren, spec = "(" ... final ")"
    cut = next((i for i, c in enumerate(s) if c in "()"), len(s))
    if cut < len(s) and (cut == 0 or s[cut] != "(" or not s.endswith(")")):
        raise RuleParseError(f"bad rule {text!r}")
    tool, spec = s[:cut].strip(), (s[cut + 1:-1] if cut < len(s) else None)
    if spec is not None:
        spec = spec.strip()
        if spec == "":
            raise RuleParseError(f"empty spec in {text!r}")
    return Rule(tool=tool, spec=spec, decision=decision, text=text.strip())


# ------------------------------------------------------------- mode defaults

def mode_default(mode: str, kind: str, defaults: dict[str, Any] | None = None) -> PermissionResult:
    """Default decision of ``mode`` for a tool ``kind`` when no rule matched.

    Read-only tools are allowed everywhere (unless ``defaults.read`` is ``ask``). Network and MCP ask everywhere.
    Writes/exec: guard -> ``defaults.guard`` (default allow), sandbox ->
    ``defaults.sandbox`` (default ask), local (and unknown modes) -> ask, fixed.
    """
    defaults = defaults or {}
    if kind == KIND_READ:
        # ``permissions.defaults.read: ask`` (env AI_REX_PERMISSIONS__DEFAULTS__READ=ask) makes reads ask too.
        return ASK if str(defaults.get("read", "allow")).lower() == "ask" else ALLOW
    if kind in (KIND_NETWORK, KIND_MCP):
        return ASK
    if mode == MODE_GUARD:
        return _DECISIONS.get(str(defaults.get("guard", "allow")).lower(), ALLOW)
    if mode == MODE_SANDBOX:
        return _DECISIONS.get(str(defaults.get("sandbox", "ask")).lower(), ASK)
    return ASK


@dataclass(frozen=True)
class RuleVerdict:
    """Outcome of :meth:`PermissionRules.evaluate`.

    ``source``: ``deny`` / ``ask`` / ``allow`` (a rule matched), ``unsafe``
    (substitution forced an ask) or ``default`` (mode default). ``rule`` is the
    rule text that decided, if any.
    """

    decision: PermissionResult
    kind: str
    source: str
    rule: str | None = None
    reason: str = ""


def buffer_target(tool: str, args: dict[str, Any]) -> str | None:
    """The path an allow-buffer entry is about for this call, or None (not a path call).

    fileops: ``path`` (``root`` for glob, ``.`` when missing); edit: ``path``; bash: the working
    directory ``cwd`` (``.`` when missing).
    """
    if tool == "fileops":
        op = _fileops_op(args)
        raw = args.get("root") if op == "glob" else args.get("path")
        return str(raw) if isinstance(raw, str) and raw.strip() else "."
    if tool == "edit":
        raw = args.get("path")
        return str(raw) if isinstance(raw, str) and raw.strip() else None
    if tool == "bash":
        raw = args.get("cwd")
        return str(raw) if isinstance(raw, str) and raw.strip() else "."
    return None


def _strict_subjects(tool: str, args: dict[str, Any], subjects: list[str], mode: str) -> tuple[list[str], str, bool]:
    """Subjects deny / ask rules see, why an allow rule may not auto-allow (``""``: it may) and ``too_deep``."""
    if tool == "bash":
        command = str(args.get("command", ""))
        strict, too_deep = deny_subjects(command)
        why = allow_blocker(command)
        if why and mode != MODE_GUARD:
            # Guard mode: the container is the boundary, no whitelist there.
            return strict, f"Auto-allow only for a single simple command of safe characters ({why})", too_deep
        if too_deep and mode != MODE_GUARD:
            return strict, "Nested shell commands too deep to check", too_deep
        if args.get("env"):
            # Extra variables (PATH, LD_PRELOAD, GIT_SSH_COMMAND ...) change what runs.
            return strict, "A command with extra environment variables is never auto-allowed", too_deep
        return strict, "", too_deep
    if tool == "fileops" and _fileops_op(args) in _SEARCH_FILE_OPS:
        # list/glob/grep read below their root: a root inside a path whose
        # reading is denied is denied too (fileops(read:secrets/**) covers
        # grep in secrets/sub). A root ABOVE a denied path is not caught.
        root = subjects[0].partition(":")[2]
        child = _ANY_CHILD if root == "." else root.rstrip("/") + "/" + _ANY_CHILD
        return subjects + [f"read:{root}", f"read:{child}"], "", False
    return subjects, "", False


# ----------------------------------------------------------------- engine

class PermissionRules:
    """Rule set for one workspace.

    ``config`` is the ``permissions:`` section of the user config (a dict with
    optional ``defaults``, ``allow``, ``ask``, ``deny``). Bad rule strings are
    skipped and listed in ``errors``. Allow-always rules for the workspace are
    loaded from the per-workspace store (``store_dir`` overrides the location;
    ``persist=False`` keeps them in memory only).
    """

    def __init__(
        self,
        config: dict[str, Any] | None = None,
        workspace: str | os.PathLike[str] = ".",
        *,
        store_dir: str | os.PathLike[str] | None = None,
        persist: bool = True,
    ) -> None:
        config = config if isinstance(config, dict) else {}
        self.workspace = str(Path(workspace).resolve()) if str(workspace) in (".", "") else str(workspace)
        self.defaults: dict[str, Any] = dict(config.get("defaults") or {})
        self.errors: list[str] = []
        self.allow: list[Rule] = self._parse_list(config.get("allow"), ALLOW)
        self.ask: list[Rule] = self._parse_list(config.get("ask"), ASK)
        self.deny: list[Rule] = self._parse_list(config.get("deny"), DENY)
        self._persist = persist
        # Persistent allow buffer (see allow_buffer.py); attached by the gate when configured.
        self.buffer: Any = None
        self._store = store_path(self.workspace, store_dir)
        self._stored: list[str] = load_store(self._store) if persist else []
        for text in self._stored:
            try:
                self.allow.append(parse_rule(text, ALLOW))
            except RuleParseError as exc:
                self.errors.append(str(exc))

    def use_store_file(self, path: str | os.PathLike[str]) -> None:
        """Keep allow-always rules in ``path`` (one file for every workspace) instead of the per-workspace store."""
        self._store = Path(path).expanduser()
        self._persist = True
        for text in load_store(self._store):
            if text in self._stored:
                continue
            self._stored.append(text)
            try:
                self.allow.append(parse_rule(text, ALLOW))
            except RuleParseError as exc:
                self.errors.append(str(exc))

    def _parse_list(self, items: Any, decision: PermissionResult) -> list[Rule]:
        out: list[Rule] = []
        if isinstance(items, str):
            items = [items]
        for text in items or []:
            try:
                out.append(parse_rule(text, decision))
            except RuleParseError as exc:
                self.errors.append(str(exc))
        return out

    # -- evaluation
    def evaluate(self, tool: str, args: dict[str, Any] | None, mode: str = MODE_LOCAL) -> RuleVerdict:
        """Decide one tool call. Precedence: deny > ask > allow > allow buffer > mode default."""
        args = args or {}
        kind = classify(tool, args)
        if tool == "bash":
            early = self._too_complex_verdict(str(args.get("command", "")), kind)
            if early is not None:
                return early
        subjects = _subjects(tool, args, self.workspace)
        strict_subjects, unsafe, too_deep = _strict_subjects(tool, args, subjects, mode)
        buffer_path = buffer_target(tool, args)
        if (self.buffer is not None and buffer_path is not None and kind == KIND_WRITE
                and self.buffer.protects(buffer_path)):
            return RuleVerdict(DENY, kind, "deny", None,
                               "Permission denied (the allow buffer folder is protected)")
        # Deny and ask see the normalised parts too (wrappers stripped, nested
        # commands); allow only ever sees the parts as written.
        hit_rule = self._deny_or_ask(tool, kind, strict_subjects or [""])
        if hit_rule is not None:
            return hit_rule
        allowed_by = self._allowed_call(tool, subjects)
        if allowed_by is not None:
            if unsafe:
                return RuleVerdict(ASK, kind, "unsafe", allowed_by.text, unsafe)
            return RuleVerdict(ALLOW, kind, "allow", allowed_by.text)
        decision = mode_default(mode, kind, self.defaults)
        if (decision == ASK and self.buffer is not None and buffer_path is not None
                and kind in (KIND_READ, KIND_WRITE)):
            # After deny, ask and allow rules, before the mode default: a path the user answered
            # "allow always" for (or a folder above it), inside the workspace only.
            hit = self.buffer.covers(kind, buffer_path)
            if hit is not None:
                return RuleVerdict(ALLOW, kind, "buffer", None, f"allow buffer: {kind} {hit}")
        if decision == ALLOW and self._guard_dynamic(tool, args, mode, strict_subjects, too_deep):
            return RuleVerdict(ASK, kind, "unsafe", None,
                               "Command word built dynamically; cannot be checked against deny rules")
        if unsafe and decision == ALLOW:
            return RuleVerdict(ASK, kind, "unsafe", None, unsafe)
        return RuleVerdict(decision, kind, "default", None, f"{mode} default for {kind}")

    def _too_complex_verdict(self, command: str, kind: str) -> RuleVerdict | None:
        """Size first: no full scan of a command too big or too nested to check in bounded time.

        Never ALLOW; DENY only when a cheap scan of the beginning already hits a deny rule. None: not too complex.
        """
        why = too_complex(command)
        if not why:
            return None
        prefix_subjects = deny_subjects(command[:PREFIX_SCAN_CHARS])[0]
        for rule in self.deny:
            if any(rule.matches_subject("bash", s) for s in prefix_subjects):
                return RuleVerdict(DENY, kind, "deny", rule.text, f"Permission denied (rule {rule.text})")
        return RuleVerdict(ASK, kind, "unsafe", None, f"Command too complex to check ({why})")

    def _deny_or_ask(self, tool: str, kind: str, subjects: list[str]) -> RuleVerdict | None:
        for rule in self.deny:
            if any(rule.matches_subject(tool, s) for s in subjects):
                return RuleVerdict(DENY, kind, "deny", rule.text, f"Permission denied (rule {rule.text})")
        for rule in self.ask:
            if any(rule.matches_subject(tool, s) for s in subjects):
                return RuleVerdict(ASK, kind, "ask", rule.text, f"Ask required (rule {rule.text})")
        return None

    def _allowed_call(self, tool: str, subjects: list[str]) -> Rule | None:
        """The allow rule that covers every subject (a bare tool rule when there are none), or None."""
        if subjects and all(self._allowed(tool, s) for s in subjects):
            return self._allowed(tool, subjects[0])
        if not subjects:
            return next((r for r in self.allow if r.tool_matches(tool) and r.spec is None), None)
        return None

    def _guard_dynamic(self, tool: str, args: dict[str, Any], mode: str, strict_subjects: list[str],
                       too_deep: bool) -> bool:
        # Guard mode has no whitelist, so deny/ask rules are the only brake. A command whose
        # word is built at run time (`$(echo rm) -rf /`, backticks, globs, xargs, also behind
        # sudo/env/time/`(`/`if`...) cannot be matched against them without a real shell
        # parser: ask instead of allowing. Heuristic; the container is the real boundary.
        return (tool == "bash" and mode == MODE_GUARD
                and any(r.tool_matches(tool) for r in self.deny + self.ask)
                and (too_deep or dynamic_command_word(str(args.get("command", "")), strict_subjects)))

    def _allowed(self, tool: str, subject: str) -> Rule | None:
        for rule in self.allow:
            if rule.matches_subject(tool, subject):
                return rule
        return None

    # -- allow always
    def exact_rules(self, tool: str, args: dict[str, Any] | None) -> list[str]:
        """Exact rule strings that would allow precisely this call (one per bash part)."""
        args = args or {}
        if tool == "bash" and too_complex(str(args.get("command", ""))):
            return []  # never store rules for a command too complex to check
        subjects = _subjects(tool, args, self.workspace)
        if tool == "webfetch":
            host = _host(subjects[0])
            # Escaped: a host such as "*" must not become an allow-everything rule.
            return [f"webfetch(domain:{escape_glob(host)})"] if host else []
        if tool == "bash":
            # Never store junk such as bash(1) or bash(>&2): a part made only of
            # digits and redirect characters is not a command.
            return [f"bash({escape_glob(s)})" for s in subjects
                    if s and not re.fullmatch(r"[\d\s<>&|-]*", s)]
        if tool in ("git", "edit"):
            return [f"{tool}({escape_glob(s)})" for s in subjects if s]
        if tool == "fileops":
            op, _, path = subjects[0].partition(":")
            return [f"fileops({op}:{escape_glob(path)})"]
        return [tool]

    def add_allow_always(self, tool: str, args: dict[str, Any] | None) -> list[str]:
        """Allow this exact call for the rest of the process and persist it for the workspace.

        Returns the rule strings added (empty if nothing was addable). A call
        with command substitution still asks afterwards (see module docs).
        """
        added: list[str] = []
        for text in self.exact_rules(tool, args):
            try:
                rule = parse_rule(text, ALLOW)
            except RuleParseError:
                continue
            if text not in self._stored:
                self._stored.append(text)
            if all(r.text != text for r in self.allow):
                self.allow.append(rule)
            added.append(text)
        if added and self._persist:
            try:
                self._stored = save_store(self._store, self._stored)
            except OSError as exc:
                self.errors.append(f"cannot save {self._store}: {exc}")
        return added
