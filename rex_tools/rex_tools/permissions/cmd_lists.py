# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The bash allowed / denied command lists (security step 7g): the text files in ``permissions/data/``, parsed here.
One entry per line, ``#`` comments, ``[section]`` lines in the deny file; ``HEAD`` or ``HEAD KIND P|P`` (fnmatch,
case-folded); kinds ``sub`` ``arg`` ``tgt`` (kill targets) ``all``, and ``not`` in the allow file. Fail closed: bad or
missing shipped files give an empty allow list (everything asks) and a tiny built-in deny list, never an exception."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from functools import lru_cache
from importlib import resources

from .bash_words import _INTERPRETERS, _WRAPPERS
from .cmd_norm import Invocation

SECTIONS = ("power", "session", "selfkill", "disk", "privilege", "text")
_KINDS = ("sub", "arg", "tgt", "all")
_COMMENT = re.compile(r"(?:^|\s)#")
_PLAIN_HEAD = re.compile(r"[a-z0-9][a-z0-9._+-]*")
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


def _section(line: str, where: str) -> str:
    name = line.strip("[]").casefold()
    if name not in SECTIONS or not line.endswith("]"):
        raise ValueError(f"{where}: unknown section {line!r}")
    return name


def _entry(line: str, where: str, section: str, deny: bool) -> tuple[str, Rule]:
    parts = line.split(None, 2)
    head, kind = parts[0].casefold(), (parts[1].casefold() if len(parts) > 1 else None)
    if kind is not None and kind not in (*_KINDS, *(() if deny else ("not",))):
        raise ValueError(f"{where}: unknown kind {kind!r} for {head!r}")
    patterns = tuple(p.strip().casefold() for p in parts[2].split("|")) if len(parts) > 2 else ()
    if kind and (not patterns or not all(patterns)):
        raise ValueError(f"{where}: empty pattern for {head!r}")
    return head, Rule(section, kind, patterns)


def parse(text: str, name: str, deny: bool) -> dict[str, list[Rule]]:
    """``{head: [Rule...]}`` of one file (``[text]`` entries under the key ``[text]``); ``ValueError("name:line: why")``."""
    out: dict[str, list[Rule]] = {}
    section = ""
    for no, raw in enumerate(text.splitlines(), 1):
        line = _COMMENT.split(raw, 1)[0].strip()
        where = f"{name}:{no}"
        if not line:
            continue
        if deny and line.startswith("["):
            section = _section(line, where)
        elif deny and not section:
            raise ValueError(f"{where}: entry before the first [section]")
        elif section == "text":
            out.setdefault("[text]", []).append(Rule(section, None, (line.casefold(),)))
        else:
            head, rule = _entry(line, where, section, deny)
            out.setdefault(head, []).append(rule)
    return out


@dataclass
class Lists:
    """The allowed and denied lists. ``degraded``: the shipped files could not be read (everything asks)."""

    allow: dict[str, list[Rule]] = field(default_factory=dict)
    deny: dict[str, list[Rule]] = field(default_factory=dict)
    degraded: bool = False
    extra: set[str] = field(default_factory=set)  # heads the user answered "always" to in this session

    def __post_init__(self) -> None:
        self.texts = tuple(r.patterns[0] for r in self.deny.get("[text]", ()))
        heads = [h for h in self.deny if h != "[text]"]
        self.known = tuple(heads)
        words = sorted((h for h in heads if any(r.kind is None for r in self.deny[h])), key=len, reverse=True)
        self.sweep = re.compile(r"(?<![a-z0-9_-])(" + "|".join(map(re.escape, words)) + r")(?![a-z0-9_-])") if words else None

    def deny_hit(self, inv: Invocation) -> Rule | None:
        """The first deny rule that ``inv`` hits (a rule without a kind always hits), else None."""
        return next((r for r in self.deny.get(inv.head, ()) if _hit(r.kind, r.patterns, inv)), None)

    def allows(self, inv: Invocation) -> bool:
        """On the allowed list, and every rule line of the head passes?"""
        if inv.head in self.deny:
            return False
        rules = self.allow.get(inv.head)
        if rules is None:
            return inv.head in self.extra
        return all(not _hit("arg", r.patterns, inv) if r.kind == "not" else _hit(r.kind, r.patterns, inv) for r in rules)

    def remember(self, head: str) -> bool:
        """The user's "always": allow ``head`` for this session unless it is denied, a shell, an interpreter or a wrapper."""
        if not _PLAIN_HEAD.fullmatch(head) or head in self.deny or head in _INTERPRETERS or head in _WRAPPERS:
            return False
        self.extra.add(head)
        return True


def _read(name: str) -> str:
    return resources.files("rex_tools.permissions").joinpath("data", name).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def shipped() -> Lists:
    """The lists of the shipped data files, loaded once per process; fail closed when they cannot be read."""
    try:
        return Lists(parse(_read("bash-allow.txt"), "bash-allow.txt", False), parse(_read("bash-deny.txt"), "bash-deny.txt", True))
    except (OSError, ValueError, UnicodeError, ModuleNotFoundError):
        return Lists(deny={h: [Rule("power", None, ())] for h in CORE_DENY}, degraded=True)
