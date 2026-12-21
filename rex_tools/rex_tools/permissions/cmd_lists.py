# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The bash allowed / denied command lists (security step 7g): the text files in ``permissions/data/``, parsed here.
One entry per line, ``#`` comments, ``[section]`` lines in the deny file; ``HEAD`` or ``HEAD KIND P|P`` (fnmatch,
case-folded); kinds ``sub`` ``arg`` ``tgt`` (kill targets) ``all``, and ``not`` ``only`` ``subonly`` in the allow file
(7o: ``only`` is an option allow-list: any option not on it asks; 7p: ``family`` limits a head to a shell dialect, and the
answer "a" persists only the heads of the ``[always-ok]`` section of the allow file, a read-only set). Fail closed: bad or
missing shipped files give an empty allow list (everything asks) and a tiny built-in deny list, never an exception.
Step 7h adds the override files (``for_workspace``): the user's ``bash-allow.txt`` / ``bash-deny.txt`` in the state folder
and a project's ``.ai-rex/bash-deny.txt``. They can add allowed commands (user only) and denied commands, never remove a
shipped deny; a malformed override fails closed."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import lru_cache
from importlib import resources
from pathlib import Path

from .cmd_norm import Invocation

SECTIONS = ("power", "session", "selfkill", "disk", "privilege", "text", "never-always")
_KINDS = ("sub", "arg", "tgt", "all")
_ALLOW_KINDS = ("not", "only", "subonly", "family")  # kinds of the allow file; ``only`` / ``subonly`` keep their letter case
_SPECIAL = ("[text]", "[never]", "[always]")  # keys of the deny dict that are word lists, not heads
_COMMENT = re.compile(r"(?:^|\s)#")
_PLAIN_HEAD = re.compile(r"[a-z0-9][a-z0-9._+-]*")
_LOG = logging.getLogger("rex.permissions")
# What denies when the data files cannot be read: the unconditional power / session / privilege heads.
CORE_DENY = ("shutdown poweroff reboot halt telinit kexec stop-computer restart-computer suspend-computer logout "
             "logoff sudo su doas runas pkexec gsudo run0 psshutdown mkfs diskpart killall5").split()


@dataclass(frozen=True)
class Rule:
    """One line: ``kind`` None = always; ``allow`` entries may also have kind ``not``."""

    section: str
    kind: str | None
    patterns: tuple[str, ...]


def _hit(kind: str | None, patterns: tuple[str, ...], inv: Invocation) -> bool:
    if kind is None:
        return True
    low = inv.low
    if kind == "all":
        cands: tuple[str, ...] = (" ".join(low),)
    elif kind == "tgt":  # kill -1 1234: -1 is the signal; kill -9 -1 / kill -- -1 / kill 0: the target
        cands = low[1:] if len(low) > 1 and low[0].startswith("-") else low
    elif kind == "sub":
        plain = [a for a in low if not a.startswith("-")]
        cands = tuple(plain[:1] + ([" ".join(plain[:2])] if len(plain) > 1 else []))
    else:
        cands = low
    return any(fnmatchcase(c, p) for c in cands for p in patterns)


def _options_ok(args: tuple[str, ...], listed: tuple[str, ...]) -> bool:
    """Every option of ``args`` is on ``listed`` (exact, letter case kept): ``--name`` or ``--name=v`` by its name (no
    abbreviation), a short bundle ``-abc`` by each letter (digits are values). Stops at ``--``."""
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            if a.partition("=")[0] not in listed:
                return False
        elif a.startswith("-") and len(a) > 1 and not all(c.isdigit() or "-" + c in listed for c in a[1:]):
            return False
    return True


def _abbrev_hit(low: tuple[str, ...], patterns: tuple[str, ...]) -> bool:
    """A long option that is an abbreviation of a ``--pattern*`` (GNU / git accept ``--out`` for ``--output``)."""
    names = [a.partition("=")[0] for a in low if a.startswith("--") and len(a) > 2]
    return any(p.startswith("--") and p.rstrip("*").startswith(n) for n in names for p in patterns)


def _passes(rule: Rule, inv: Invocation) -> bool:
    """One allow-file rule line of the head."""
    if rule.kind == "not":
        return not (_hit("arg", rule.patterns, inv) or _abbrev_hit(inv.low, rule.patterns))
    if rule.kind == "family":  # `fc family cmd|ps`: the head is a cmd.exe / PowerShell tool, not the bash builtin
        return inv.family in rule.patterns
    if rule.kind == "only":
        return _options_ok(inv.args, rule.patterns)
    if rule.kind == "subonly":  # `git subonly grep|-n|...`: when the word appears, only the listed options pass
        return rule.patterns[0] not in inv.low or _options_ok(inv.args, rule.patterns[1:])
    return _hit(rule.kind, rule.patterns, inv)


def _section(line: str, where: str) -> str:
    name = line.strip("[]").casefold()
    if name not in SECTIONS or not line.endswith("]"):
        raise ValueError(f"{where}: unknown section {line!r}")
    return name


def _entry(line: str, where: str, section: str, deny: bool) -> tuple[str, Rule]:
    parts = line.split(None, 2)
    head, kind = parts[0].casefold(), (parts[1].casefold() if len(parts) > 1 else None)
    if kind is not None and kind not in (*_KINDS, *(() if deny else _ALLOW_KINDS)):
        raise ValueError(f"{where}: unknown kind {kind!r} for {head!r}")
    fold = (lambda p: p) if kind in ("only", "subonly") else str.casefold
    patterns = tuple(fold(p.strip()) for p in parts[2].split("|")) if len(parts) > 2 else ()
    if kind and (not patterns or not all(patterns)):
        raise ValueError(f"{where}: empty pattern for {head!r}")
    return head, Rule(section, kind, patterns)


def _add(out: dict[str, list[Rule]], line: str, where: str, section: str, deny: bool) -> str:
    """Add one entry line to ``out``; returns the section that is now current."""
    if deny and line.startswith("["):
        return _section(line, where)
    if deny and not section:
        raise ValueError(f"{where}: entry before the first [section]")
    if not deny and line.casefold() == "[always-ok]":
        return "always-ok"
    if section == "always-ok":  # allow file: the heads "a" may persist (read-only commands)
        out.setdefault("[always]", []).append(Rule(section, None, tuple(line.casefold().split())))
    elif section == "text":
        out.setdefault("[text]", []).append(Rule(section, None, (line.casefold(),)))
    elif section == "never-always":
        pass  # 7p: documentation only; "a" persists the [always-ok] heads of the allow file and nothing else
    else:
        head, rule = _entry(line, where, section, deny)
        out.setdefault(head, []).append(rule)
    return section


def parse(text: str, name: str, deny: bool, errors: list[str] | None = None, default: str = "") -> dict[str, list[Rule]]:
    """``{head: [Rule...]}`` of one file (``[text]`` entries under the key ``[text]``); ``ValueError("name:line: why")``.
    With ``errors`` a bad line is recorded there and skipped instead; ``default`` is the section of a file without headers."""
    out: dict[str, list[Rule]] = {}
    section = default
    for no, raw in enumerate(text.splitlines(), 1):
        line = _COMMENT.split(raw, 1)[0].strip()
        if not line:
            continue
        try:
            section = _add(out, line, f"{name}:{no}", section, deny)
        except ValueError as exc:
            if errors is None:
                raise
            errors.append(str(exc))
    return out


@dataclass
class Lists:
    """The allowed and denied lists. ``degraded``: the shipped files could not be read (everything asks)."""

    allow: dict[str, list[Rule]] = field(default_factory=dict)
    deny: dict[str, list[Rule]] = field(default_factory=dict)
    degraded: bool = False
    extra: set[str] = field(default_factory=set)  # heads the user answered "always" to in this session
    optin: set[str] = field(default_factory=set)  # privilege heads the user opted in to (ask instead of deny)
    broken: str = ""  # a bad line in an override deny file: every bash call is denied with this message
    warnings: list[str] = field(default_factory=list)
    user_file: Path | None = None  # where "always" is written (None: this session only)

    def __post_init__(self) -> None:
        self.texts = tuple(r.patterns[0] for r in self.deny.get("[text]", ()))
        self.always = frozenset(w for r in self.allow.get("[always]", ()) for w in r.patterns)
        heads = [h for h in self.deny if h not in _SPECIAL]
        self.known = tuple(heads)
        words = sorted((h for h in heads if any(r.kind is None for r in self.deny[h])), key=len, reverse=True)
        self.sweep = re.compile(r"(?<![a-z0-9_-])(" + "|".join(map(re.escape, words)) + r")(?![a-z0-9_-])") if words else None

    def deny_hit(self, inv: Invocation) -> Rule | None:
        """The first deny rule that ``inv`` hits (a rule without a kind always hits), else None."""
        return next((r for r in self.deny.get(inv.head, ()) if _hit(r.kind, r.patterns, inv)), None)

    def allows(self, inv: Invocation) -> bool:
        """On the allowed list, and every rule line of the head passes?"""
        if inv.head in self.deny or inv.head in _SPECIAL:
            return False
        rules = self.allow.get(inv.head)
        if rules is None:  # "always" (7q): a head the user's file removed keeps the SHIPPED option rules
            return inv.head in self.extra and all(_passes(r, inv) for r in shipped().allow.get(inv.head, ()))
        return all(_passes(r, inv) for r in rules)

    def remember(self, head: str) -> bool:
        """The user's "always": allow ``head`` (this session, and in the user's allow file) only when it is a read-only
        head of the ``[always-ok]`` set (7p) and not denied. Anything else is answered once: False, with a short note."""
        if not _PLAIN_HEAD.fullmatch(head) or head in self.deny or head not in self.always or self.degraded:
            if head:
                self._warn(f"'{head}' is allowed this once only: \"always\" saves read-only commands only")
            return False
        if head not in self.extra and self.user_file is not None:
            try:
                self.user_file.parent.mkdir(parents=True, exist_ok=True)
                with self.user_file.open("a", encoding="utf-8") as fh:
                    fh.write(f"\n{head}\n")  # a leading newline: the file may not end with one
            except OSError as exc:
                self._warn(f"cannot save {self.user_file}: {exc}; '{head}' is allowed for this session only")
        self.extra.add(head)
        return True

    def _warn(self, message: str) -> None:
        self.warnings.append(message)
        _LOG.warning("rex: %s", message)


def _read(name: str) -> str:
    return resources.files("rex_tools.permissions").joinpath("data", name).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def shipped() -> Lists:
    """The lists of the shipped data files, loaded once per process; fail closed when they cannot be read."""
    try:
        return Lists(parse(_read("bash-allow.txt"), "bash-allow.txt", False), parse(_read("bash-deny.txt"), "bash-deny.txt", True))
    except (OSError, ValueError, UnicodeError, ModuleNotFoundError):
        return Lists(deny={h: [Rule("power", None, ())] for h in CORE_DENY}, degraded=True)
