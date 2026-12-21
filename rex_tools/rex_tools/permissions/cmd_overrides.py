# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The override files of the bash lists (security step 7h), merged over the shipped lists by ``for_workspace``.

* ``<state folder>/bash-deny.txt`` (the user) and ``<workspace>/.ai-rex/bash-deny.txt`` (the project): denied commands,
  ADDED to the shipped denied list. Nothing removes or weakens a shipped deny.
* ``<state folder>/bash-allow.txt`` (the user, by hand or by answering ``a``): allowed commands, ``!HEAD`` (a shipped
  allowed command asks again) and ``opt-in HEAD`` (a privilege head such as ``sudo`` asks instead of being denied;
  it is still denied under ``--dangerously-skip-permissions``). A project has no allow file: it is ignored with a warning.
* The state folder is rex's protected own folder (tools and bash cannot write there). If it lies inside the workspace
  (a checkout), the user allow file could have come with the repository: it is ignored with a warning.
* Fail closed: a bad line of an allow file is ignored (one warning); a bad line of a deny file keeps the good lines and
  makes every bash call denied (``Lists.broken``); a file over 64 KB / 2000 lines is a bad file.
"""

from __future__ import annotations

from pathlib import Path

from .cmd_lists import _COMMENT, _SPECIAL, Lists, parse, shipped

MAX_BYTES, MAX_LINES = 64 * 1024, 2000
ALLOW_FILE, DENY_FILE, PROJECT_DIR = "bash-allow.txt", "bash-deny.txt", ".ai-rex"
_ACTIVE: dict[tuple[str, str], tuple[Lists, Lists]] = {}


def _read(path: Path) -> str | None:
    """The text of an override file, None when there is none; ValueError when it is unreadable or over the cap."""
    try:
        if path.stat().st_size > MAX_BYTES:
            raise ValueError(f"{path}: larger than {MAX_BYTES // 1024} KB")
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if text.count("\n") > MAX_LINES:
        raise ValueError(f"{path}: more than {MAX_LINES} lines")
    return text


def _user_allow(text: str, name: str, privilege: set[str], errors: list[str]) -> tuple[dict, set[str], set[str]]:
    """(entries, removed heads, opted-in heads) of the user's allow file; ``!HEAD`` / ``opt-in HEAD`` lines are cut out."""
    removed: set[str] = set()
    optin: set[str] = set()
    plain: list[str] = []
    for no, raw in enumerate(text.splitlines(), 1):
        line = _COMMENT.split(raw, 1)[0].strip()
        low = line.casefold()
        if line.startswith("!"):
            removed.add(low[1:].strip())
        elif low.startswith("opt-in "):
            head = low[7:].strip()
            if head in privilege:
                optin.add(head)
            else:
                errors.append(f"{name}:{no}: 'opt-in' works only for privilege heads such as sudo, not {head!r}")
        else:
            plain.append(line)
            continue
        plain.append("")  # keep the line numbers
    return parse("\n".join(plain), name, False, errors), removed, optin


def _merge_deny(deny: dict, path: Path) -> str:
    """Add the denied entries of one override file; returns the fail-closed message of a bad file, else ''."""
    try:
        text = _read(path)
    except ValueError as exc:
        return str(exc)
    if text is None:
        return ""
    errors: list[str] = []
    for head, rules in parse(text, str(path), True, errors, default="user").items():
        deny.setdefault(head, []).extend(rules)
    return f"{errors[0]} (every bash command is refused until the file is fixed)" if errors else ""


def _user_allow_file(base: Lists, state: Path, workspace: Path, notes: list[str]) -> tuple[dict, set, set, Path | None]:
    path = state / ALLOW_FILE
    if state.resolve().is_relative_to(workspace.resolve()):
        if path.exists():
            notes.append(f"{path} is ignored: the state folder lies inside the workspace, so the file could come from the repository")
        return {}, set(), set(), None
    privilege = {h for h, rules in base.deny.items() if any(r.section == "privilege" for r in rules)}
    try:
        text = _read(path)
    except ValueError as exc:
        notes.append(f"{exc}; the file is ignored")
        return {}, set(), set(), None
    errors: list[str] = []
    allow, removed, optin = _user_allow(text or "", str(path), privilege, errors)
    notes.extend(f"{e} (line ignored)" for e in errors)
    return allow, removed, optin, path


def build(base: Lists, state: Path | None, workspace: str) -> Lists:
    """``base`` (the shipped lists) with the user's and the project's override files merged in."""
    if state is None:
        return base
    notes: list[str] = []
    deny = {h: list(r) for h, r in base.deny.items()}
    allow = {h: list(r) for h, r in base.allow.items()}
    ws = Path(workspace)
    broken = ""
    for path in (state / DENY_FILE, ws / PROJECT_DIR / DENY_FILE):
        broken = broken or _merge_deny(deny, path)
    if (ws / PROJECT_DIR / ALLOW_FILE).exists():
        notes.append(f"{ws / PROJECT_DIR / ALLOW_FILE} is ignored: a project cannot add allowed commands")
    mine, removed, optin, user_file = _user_allow_file(base, state, ws, notes)
    for head, rules in mine.items():
        if head in _SPECIAL:
            continue  # a user file cannot add heads to the [always-ok] set
        if head in deny:
            notes.append(f"'{head}' is on the denied list: its entry in {state / ALLOW_FILE} is ignored")
        else:
            allow.setdefault(head, []).extend(rules)
    for head in removed:
        allow.pop(head, None)
    lists = Lists(allow, deny, base.degraded, set(), optin, broken, [], user_file)
    for note in notes:
        lists._warn(note)
    return lists


def for_workspace(workspace: str | Path) -> Lists:
    """The lists in force for ``workspace``: shipped + overrides, loaded once per (state folder, workspace)."""
    from ..host import state_home
    base = shipped()
    try:
        state: Path | None = Path(state_home())
    except Exception:  # no state folder: the shipped lists alone
        state = None
    key = (str(state), str(workspace))
    hit = _ACTIVE.get(key)
    if hit is None or hit[0] is not base:
        hit = _ACTIVE[key] = (base, build(base, state, str(workspace)))
    return hit[1]
