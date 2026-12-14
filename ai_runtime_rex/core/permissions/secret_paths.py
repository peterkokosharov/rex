# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The minimal built-in deny for secret folders, active only with ``--dangerously-skip-permissions``.

A bash command whose words name ``.ssh``, ``.claude``, ``.aws`` or ``.gnupg`` as a path component (``~/.ssh/id_rsa``,
``$HOME/.aws``, ``%USERPROFILE%\\.ssh``, ``/home/x/.ssh``, ``cd .gnupg``), and a fileops / edit call on such a path, is
denied. Best effort: a name built at run time (``~/.s""sh``, a glob, a variable) is not seen; the opaque-command
refusal and the Docker guard are the other layers. Without the flag nothing here applies (the gate asks as before).
"""

from __future__ import annotations

import re
from typing import Any

SECRET_NAMES = (".ssh", ".claude", ".aws", ".gnupg")
_NAMES = "|".join(re.escape(n) for n in SECRET_NAMES)
_WORD = re.compile(rf"(?:^|[\s/\\\"'=:~(<>;|&`{{,])(?:{_NAMES})(?=$|[\s/\\\"';|&)<>`}},:*?])", re.IGNORECASE)
_PATH_KEYS = ("path", "root", "src", "source", "dest", "destination", "from", "to", "target", "file", "cwd", "pattern", "include")
MESSAGE = ("Permission denied (secret folder: .ssh, .claude, .aws and .gnupg are refused while permissions are "
           "skipped; best effort. Run without --dangerously-skip-permissions to be asked)")


def names_secret(text: str) -> bool:
    """True when ``text`` (a command line or a path) names one of the secret folders as a path component."""
    return bool(_WORD.search(str(text)))


def touches_secret(tool: str, args: dict[str, Any]) -> bool:
    if tool == "bash":
        return names_secret(str(args.get("command", "")))
    if tool in ("fileops", "edit"):
        return any(names_secret(str(args[k])) for k in _PATH_KEYS if args.get(k))
    return False


def _secret_path(text: Any) -> bool:
    return any(part.lower() in SECRET_NAMES for part in re.split(r"[/\\]", str(text)))


def hide(result: Any) -> Any:
    """A fileops list / glob / grep result without paths inside a secret folder (other results pass unchanged)."""
    if isinstance(result, dict):
        return {k: hide(v) if k in ("files", "matches") else v for k, v in result.items()}
    if isinstance(result, list):
        return [x for x in result if not _secret_path(x.get("path", "") if isinstance(x, dict) else x)]
    return result


def prune_walk(walk: Any) -> Any:
    """An ``os.walk`` style iterator that never descends into a secret folder (edits ``dirnames`` in place)."""
    for dirpath, dirnames, fnames in walk:
        dirnames[:] = [d for d in dirnames if d.lower() not in SECRET_NAMES]
        yield dirpath, dirnames, fnames
