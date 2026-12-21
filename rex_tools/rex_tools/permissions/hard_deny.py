# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Hard deny (security step 7d): a command that would shut down, restart, log out, lock or suspend the machine is
refused in every mode, also with ``--dangerously-skip-permissions``. Tables of heads over :func:`normalise`."""

from __future__ import annotations

import re
from typing import Any

from .cmd_norm import FAMILIES, KNOWN_HEADS, Invocation, normalise

MESSAGE = ("Permission denied (machine power/session: '{}' would shut down, restart, log out, lock or suspend this "
           "machine; rex never does this, in any mode)")
ALWAYS = frozenset((
    "shutdown poweroff reboot halt telinit kexec rtcwake zzz pm-suspend pm-hibernate logout logoff tsdiscon rwinsta "
    "psshutdown psshutdown64 stop-computer restart-computer suspend-computer gnome-session-quit xfce4-session-logout "
    "lxsession-logout cinnamon-session-quit kshutdown wlogout cgsession slock xlock i3lock swaylock xsecurelock "
    "physlock vlock xflock4 dm-tool xdg-screensaver gnome-screensaver-command cinnamon-screensaver-command "
    "mate-screensaver-command").split())
# head -> (how, pattern): "pos" = the first two non-option arguments joined, "any" = any one argument
_VERBS = r"poweroff|reboot|halt|kexec|suspend|hibernate|hybrid-sleep|suspend-then-hibernate|soft-reboot"
_WMI = re.compile(r"^(shutdown|reboot|win32shutdown(tracker)?)$", re.I)
_DBUS = re.compile(r"\b(logout|logoff|poweroff|reboot|suspend|hibernate|halt|shutdown|lockscreen|locksession|lock|"
                   r"terminatesession|terminateuser|killsession|killuser)\b", re.I)
_USER = re.compile(r"^(-u|-U($|[^A-Za-z])|--e?uid|--user)")  # case matters: -USR1 is a signal
_OSA = re.compile(r"(?is)(?=.*(system events|loginwindow|finder))(?=.*(log ?out|shut ?down|restart|sleep|aevt(rsdn|rrst|slp|rlgo)))")
_RULES: dict[str, tuple[str, re.Pattern[str]]] = {
    "init": ("any", re.compile(r"^(0|6|1|s|single|runlevel[06])$", re.I)),
    "systemctl": ("pos", re.compile(rf"({_VERBS}|emergency|rescue|isolate (rescue|emergency|poweroff|reboot|halt|kexec))\b", re.I)),
    "loginctl": ("pos", re.compile(rf"({_VERBS}|terminate-\S+|kill-\S+|lock-sessions?)\b", re.I)),
    "launchctl": ("pos", re.compile(r"(reboot|userspace-reboot|halt|logout)\b", re.I)),
    "pmset": ("pos", re.compile(r"(sleepnow|displaysleepnow|restoredefaults)\b", re.I)),
    "mate-session-save": ("any", re.compile(r"^--(logout|shutdown-dialog|logout-dialog)$")),
    "wsl": ("any", re.compile(r"^(--shutdown|--terminate|-t)$", re.I)),
    "wmic": ("any", _WMI), "invoke-cimmethod": ("any", _WMI), "invoke-wmimethod": ("any", _WMI),
    "pkill": ("any", _USER), "killall": ("any", _USER), "osascript": ("all", _OSA),
    "qdbus": ("any", _DBUS), "dbus-send": ("any", _DBUS), "gdbus": ("any", _DBUS), "busctl": ("any", _DBUS),
}
# Names that give the call away wherever they appear (outer text, nested, decoded, interpreter code), casefolded.
API_SWEEP = ("exitwindowsex", "initiatesystemshutdown", "initiateshutdown", "lockworkstation", "setsuspendstate",
             "ntshutdownsystem", "ntsetsystempowerstate", "win32shutdown", "wtslogoffsession", "wtsdisconnectsession",
             "shutdownwindows", "sysrq-trigger", "/sys/power/state")
HARD_HEADS = tuple(dict.fromkeys((*KNOWN_HEADS, *ALWAYS, *_RULES, "rundll32")))
UNFOLLOWED = ("too complex", "too deep", "brace expansion")  # opaque reasons that skip mode refuses
_DIALECTS = {"powershell": ("ps",), "cmd": ("cmd",)}  # every other shell kind is a POSIX one


def _hit(call: Invocation) -> bool:
    if call.head in ALWAYS:
        return True
    if call.head == "kill":  # kill -1 / kill -9 -1 / kill 0: every process of the user or the group
        pids = call.args[1:] if len(call.args) > 1 else call.args
        return any(a in ("-1", "0") for a in pids)
    how, pattern = _RULES.get(call.head, ("", None))
    if pattern is None:
        return False
    if how == "pos":
        return bool(pattern.match(" ".join([x for x in call.args if not x.startswith("-")][:2])))
    return bool(pattern.search(" ".join(call.args))) if how == "all" else any(pattern.search(x) for x in call.args)


def inspect(command: str, shell: str | None = None) -> tuple[str | None, bool]:
    """(refusal message or None, the normaliser could not follow the text: too complex / too deep / brace group).

    ``shell`` is the kind of the shell that runs ``command`` (sh, bash, powershell, cmd; None = not known, all dialects
    are tried). Errors propagate: the callers fail closed."""
    fams = _DIALECTS.get(shell, ("posix",)) if shell else FAMILIES
    norm = normalise(command, fams, HARD_HEADS)
    unsure = any(r in norm.opaque for r in UNFOLLOWED)
    for call in norm.calls:
        if _hit(call):
            return MESSAGE.format(call.raw[:60]), unsure
    low = [t.casefold() for t in norm.texts]
    sweep = next((n for n in API_SWEEP if any(n in t for t in low)), None)
    return (MESSAGE.format(sweep) if sweep else None), unsure


def refusal(command: str, shell: str | None = None) -> str | None:
    """The refusal message if ``command`` hits the tables, else None (see :func:`inspect`)."""
    return inspect(command, shell)[0]


def shell_kind(config: Any) -> str | None:
    """The kind of the shell the bash tool uses (``sh`` in the Docker guard); None when it is not known."""
    from ..bash import config_shell, shell_choice
    if config is None:
        return None
    if not config.get("cli.unsafe_local_tools"):
        return "sh"
    choice = shell_choice(config)
    shell = config_shell(config) if choice == "auto" else None
    return (shell.kind if shell else None) if choice == "auto" else choice
