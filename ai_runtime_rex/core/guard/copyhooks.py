# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""The sync points of the guard copy mode that the app and the tools call (design 2026-12-01, section 3):
end of an agent turn, before a rex ``git`` call, the ``/sync`` command and the end of the session.

All of them act on the one process-wide guard client and do nothing when there is none, when it runs in
legacy mount mode, or when its copy session has not started. A failing turn-end sync is reported on stderr and
never breaks an answer.
"""

from __future__ import annotations

import sys
from typing import Any

from .sync import Approver, CopySession, SyncReport

_approver: Approver | None = None
_approver_set = False


def set_approver(approver: Approver | None) -> None:
    """The function that asks the user about held files (the REPL sets one; one-shot and bridge runs have none,
    so a held file never lands there)."""
    global _approver, _approver_set
    _approver, _approver_set = approver, True


def current_approver() -> Approver | None:
    """The approver set by the app, else (once) the terminal one when stdin and stderr are a terminal."""
    global _approver, _approver_set
    if not _approver_set:
        from .copyprompt import terminal_approver
        _approver, _approver_set = terminal_approver(), True
    return _approver


def copy_mode_enabled(config: Any) -> bool:
    """True when ``config`` selects copy mode and the tools are not the local (unsafe) ones."""
    if config is None:
        return False
    if config.get("cli.unsafe_local_tools"):
        return False
    return str(config.get("docker_guard.mode") or "copy").strip().lower() != "mount"


def _active() -> tuple[Any, CopySession] | None:
    import ai_runtime_rex.core.guard as guard
    client = getattr(guard, "_guard_client", None)
    session = getattr(client, "copy_session", None) if client is not None else None
    return (client, session) if session is not None else None


def _say(text: str) -> None:
    sys.stderr.write(f"ai-rex: {text}\n")
    sys.stderr.flush()


def run_sync(dry: bool = False) -> SyncReport | None:
    """One sync now; None when no copy session runs. Errors propagate."""
    active = _active()
    if active is None:
        return None
    client, session = active
    return session.sync(client, current_approver(), dry=dry)


def turn_end() -> None:
    """After each agent turn (sync = turn): land the container's work on the host."""
    active = _active()
    if active is None or active[0].copy is None or active[0].copy.sync_mode != "turn":
        return
    try:
        report = run_sync()
    except Exception as e:
        _say(f"copy sync failed: {e}")
        return
    if report is not None and not report.empty:
        _say(report.format())


def sync_before_git() -> None:
    """Before a rex git call: the host worktree must show what the agent did. A failure stops the git call."""
    try:
        report = run_sync()
    except Exception as e:
        raise RuntimeError(f"git was not run: the copy sync failed first ({e})") from None
    if report is not None and not report.empty:
        _say(report.format())


def sync_command(args: dict[str, Any]) -> int:
    """``/sync`` and ``/sync --dry`` of the REPL."""
    try:
        report = run_sync(dry=bool(args.get("dry")))
    except Exception as e:
        sys.stdout.write(f"sync failed: {e}\n")
        return 1
    sys.stdout.write((report.format() if report is not None else "no copy session (legacy mount mode or no guard "
                      "started yet): nothing to sync") + "\n")
    return 0


def session_end() -> None:
    """At the end of the session: last sync, stop the guard, remove the volume; say where held files were saved."""
    from .gitwatch import session_end_report
    session_end_report()  # mount mode: last check of the git control files (a no-op without a watched workspace)
    active = _active()
    if active is None:
        return
    client, session = active
    try:
        report = session.close(client, current_approver())
    except Exception as e:
        _say(f"copy session end failed: {e}")
        return
    if report is not None and not report.empty:
        _say(report.format())
    for folder in session.saved_paths():
        _say(f"container versions of held or conflicting files are saved under {folder}")
