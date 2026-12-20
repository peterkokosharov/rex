# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""Install-time shell choice for Windows, kept in the install folder's ``rex.config`` (``[tools]``).

At install time (``scripts/install_ai_rex.py``, or ``install.cmd`` in the install folder to redo only this step):

* Git Bash found (PATH, ``%LOCALAPPDATA%\\Programs\\Git\\bin\\bash.exe``, ``%ProgramFiles%\\Git\\bin\\bash.exe``)
  -> ``tools.shell = bash`` with its full path, without asking;
* not found -> ask once: 1) PowerShell (pwsh if present, else Windows PowerShell 5.1)  2) cmd;
  ``--shell`` answers it for a non-interactive install, and without a terminal the answer is PowerShell.

The choice is written as ``shell`` / ``shell_path`` in the ``[tools]`` section of ``<install>/rex.config`` (the
file is created from ``rex.config.example`` when missing; other lines and comments are kept). The installer
records it only into a rex.config it has just created; ``install.cmd`` replaces the two lines on request.
Installs made before rex.config keep working: their ``<install>/ai-rex.json`` is still read as a fallback.

At run time the precedence is ``--shell`` > ``AI_REX_SHELL`` > config ``tools.shell`` > rex.config ``[tools]`` >
(Windows) the older ``ai-rex.json`` record > automatic detection (only without a setting, e.g. from a repo
checkout). A recorded shell that no longer exists gives one stderr line and PowerShell for that run (never a
silent cmd).

On Linux, macOS and the BSDs (``install.sh``) a new install records the login shell: ``shell = bash`` (meaning
"a POSIX-style shell at shell_path") and ``shell_path = $SHELL`` when that is an executable file, else the per-OS
default (BSD ``/bin/sh``; Linux bash, sh; macOS zsh, bash, sh). The syntax family (sh, bash, zsh, ...) is taken
from the basename of shell_path at run time. An update keeps a shell already set.

    python -m ai_runtime_rex.runtime.shellsetup DEST [--shell git-bash|powershell|cmd]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

_BASH_EXE = "bash.exe"

SETTINGS_NAME = "ai-rex.json"  # older installs; read as a fallback, no longer written
CONFIG_NAME = "rex.config"
EXAMPLE_NAME = "rex.config.example"
_HEADER = re.compile(r"^\s*\[([^\]]*)\]")
_TOOLS_KEY = re.compile(r"^(shell|shell_path)\s*[=:]", re.IGNORECASE)
MINIMAL_CONFIG = """# ai-rex settings (INI). Full example with every option: rex.config.example in this folder.
# Precedence: command-line flag > environment variable > this file > built-in default.

[tools]
"""
CHOICES = ("git-bash", "powershell", "cmd")
_KIND = {"git-bash": "bash", "powershell": "powershell", "cmd": "cmd"}


def settings_path(install: Path) -> Path:
    return Path(install) / SETTINGS_NAME


def read_settings(install: Optional[Path]) -> dict[str, Any]:
    """The install folder's settings ({} when missing or unreadable)."""
    if install is None:
        return {}
    try:
        data = json.loads(settings_path(install).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_settings(install: Path, data: dict[str, Any]) -> Path:
    """Write the settings atomically (temporary file + rename)."""
    path = settings_path(install)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return path


def find_git_bash(environ: Optional[Mapping[str, str]] = None, which: Optional[Callable[[str], Any]] = None,
                  isfile: Callable[[str], bool] = os.path.isfile) -> Optional[str]:
    """Git Bash: ``bash.exe`` on PATH (not the WSL launcher), then the two standard Git for Windows folders."""
    env = os.environ if environ is None else environ
    if which is None:
        import shutil
        which = shutil.which
    found = which("bash")
    if found:
        low = str(found).lower().replace("\\", "/")
        if low.endswith(".exe") and "/system32/" not in low and "/windowsapps/" not in low:
            if low.endswith("/usr/bin/bash.exe"):
                # Inside Git Bash, PATH finds <git>/usr/bin/bash.exe; <git>/bin/bash.exe is the launcher that
                # sets up the Git Bash environment (PATH with the Unix tools) for a program started from Windows.
                top = os.path.dirname(os.path.dirname(os.path.dirname(str(found))))
                wrapper = os.path.join(top, "bin", _BASH_EXE)
                if isfile(wrapper):
                    return wrapper
            return str(found)
    for var, rel in (("LOCALAPPDATA", ("Programs", "Git", "bin", _BASH_EXE)),
                     ("ProgramFiles", ("Git", "bin", _BASH_EXE))):
        root = env.get(var)
        if root:
            cand = os.path.join(root, *rel)
            if isfile(cand):
                return cand
    return None


def find_choice_path(choice: str, environ: Optional[Mapping[str, str]] = None,
                     which: Optional[Callable[[str], Any]] = None,
                     isfile: Callable[[str], bool] = os.path.isfile) -> Optional[tuple[str, str]]:
    """(path, label) for ``powershell`` (pwsh, then Windows PowerShell 5.1) or ``cmd``; None if absent."""
    env = os.environ if environ is None else environ
    if which is None:
        import shutil
        which = shutil.which
    system_root = env.get("SystemRoot") or r"C:\Windows"
    if choice == "powershell":
        for name, label in (("pwsh", "PowerShell 7"), ("powershell", "Windows PowerShell 5.1")):
            path = which(name)
            if path and str(path).lower().endswith(".exe"):
                return str(path), label
        cand = os.path.join(system_root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        return (cand, "Windows PowerShell 5.1") if isfile(cand) else None
    if choice == "cmd":
        cand = os.path.join(system_root, "System32", "cmd.exe")
        return (cand, "cmd.exe") if isfile(cand) else None
    return None


def ask_choice(ask: Callable[[str], str], out: Any) -> str:
    """Ask once (no Git Bash): 1) PowerShell  2) cmd. Empty or anything else = PowerShell."""
    print("Git Bash was not found. Which shell should ai-rex use for commands?", file=out)
    print("  1) PowerShell (pwsh if present, else Windows PowerShell 5.1)", file=out)
    print("  2) cmd", file=out)
    try:
        answer = ask("Choice [1]: ").strip()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    return "cmd" if answer == "2" else "powershell"


def choose_shell(choice: Optional[str] = None, *, interactive: bool = False, ask: Callable[[str], str] = input,
                 out: Any = None, environ: Optional[Mapping[str, str]] = None,
                 which: Optional[Callable[[str], Any]] = None,
                 isfile: Callable[[str], bool] = os.path.isfile) -> dict[str, str]:
    """The ``tools`` settings to record: ``{"shell": kind, "shell_path": path, "shell_label": label}``.

    ``choice`` (``--shell``) wins; else Git Bash when found (no question); else the question when
    ``interactive``, else PowerShell. Raises SystemExit when the wanted shell is not installed.
    """
    out = out or sys.stdout
    if choice is not None and choice not in CHOICES:
        raise SystemExit(f"unknown shell {choice!r} (use {', '.join(CHOICES)})")
    if choice in (None, "git-bash"):
        bash = find_git_bash(environ, which, isfile)
        if bash:
            return {"shell": "bash", "shell_path": bash, "shell_label": "Git Bash"}
        if choice == "git-bash":
            raise SystemExit("Git Bash not found (install Git for Windows, or use --shell powershell / cmd)")
        choice = ask_choice(ask, out) if interactive else "powershell"
    found = find_choice_path(choice, environ, which, isfile)
    if found is None and choice == "cmd":
        raise SystemExit("cmd.exe not found")
    if found is None:
        raise SystemExit("PowerShell not found (use --shell cmd)")
    return {"shell": _KIND[choice], "shell_path": found[0], "shell_label": found[1]}


def set_tools_lines(text: str, values: Mapping[str, str]) -> str:
    """``text`` (a rex.config) with ``shell`` / ``shell_path`` in ``[tools]`` set to ``values``; every other line,
    comment and section is kept. A missing ``[tools]`` section is appended."""
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if (m := _HEADER.match(line)) and m.group(1).strip() == "tools"),
                 None)
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("[tools]")
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if _HEADER.match(lines[i])), len(lines))
    body = [line for line in lines[start + 1:end] if not _TOOLS_KEY.match(line)]
    new = [f"{key} = {values[key]}" for key in ("shell", "shell_path") if values.get(key)]
    lines[start + 1:end] = new + body
    return "\n".join(lines) + "\n"


def config_has_shell(install: Path) -> bool:
    """True when ``<install>/rex.config`` already sets ``[tools] shell``."""
    from ai_runtime_rex.runtime.rexconfig import RexConfigError, load
    path = Path(install) / CONFIG_NAME
    if not path.is_file():
        return False
    try:
        return "shell" in load(path).tools
    except RexConfigError:
        return True  # a file we cannot read is the user's to fix; never rewrite it


def record(install: Path, tools: Mapping[str, str]) -> Path:
    """Write ``shell`` / ``shell_path`` into ``[tools]`` of ``<install>/rex.config`` (created from the example, or a
    minimal file, when missing). Atomic: temporary file + rename. Returns the rex.config path."""
    install = Path(install)
    path = install / CONFIG_NAME
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
    elif (install / EXAMPLE_NAME).is_file():
        text = (install / EXAMPLE_NAME).read_text(encoding="utf-8-sig")
    else:
        text = MINIMAL_CONFIG
    text = set_tools_lines(text, tools)
    from ai_runtime_rex.runtime.rexconfig import parse
    parse(text, path)  # never leave a file behind that ai-rex would refuse
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def setup(install: Path, choice: Optional[str] = None, *, interactive: Optional[bool] = None,
          out: Any = None, keep_existing: bool = False, **finders: Any) -> Optional[dict[str, str]]:
    """Detect / ask and record the shell (Windows only; returns None elsewhere). ``keep_existing``: leave a
    rex.config that already sets ``[tools] shell`` alone (the installer's update path)."""
    out = out or sys.stdout
    if os.name != "nt" and not finders.get("force"):
        return None
    finders.pop("force", None)
    if keep_existing and config_has_shell(install):
        print(f"shell: kept the setting in {Path(install) / CONFIG_NAME} (install.cmd records it again)", file=out)
        return None
    if interactive is None:
        interactive = bool(sys.stdin and sys.stdin.isatty())
    tools = choose_shell(choice, interactive=interactive, out=out, **finders)
    path = record(install, {"shell": tools["shell"], "shell_path": tools["shell_path"]})
    print(f"shell: {tools['shell_label']} ({tools['shell_path']}), recorded in {path}", file=out)
    return tools


def posix_tools(environ: Optional[Mapping[str, str]] = None, platform: Optional[str] = None,
                isfile: Callable[[str], bool] = os.path.isfile,
                executable: Optional[Callable[[str], bool]] = None,
                which: Optional[Callable[[str], Any]] = None) -> Optional[dict[str, str]]:
    """Linux / macOS / BSD: ``{"shell": "bash", "shell_path": ..., "shell_label": ...}`` from ``SHELL`` (an
    executable absolute path), else the per-OS default; None when no shell is found at all."""
    from rex_tools.bash import login_shell, posix_default, shell_family
    kwargs = {"executable": executable} if executable is not None else {}
    path = login_shell(environ if environ is not None else os.environ, isfile, **kwargs)
    how = "login shell $SHELL"
    if path is None:
        path = posix_default(platform, which, isfile)
        how = "default for this OS ($SHELL unusable)"
    if path is None:
        return None
    return {"shell": "bash", "shell_path": path, "shell_label": f"{shell_family(path)}, {how}"}


def setup_posix(install: Path, *, keep_existing: bool = False, out: Any = None,
                **finders: Any) -> Optional[dict[str, str]]:
    """Record the login shell in ``<install>/rex.config`` (Linux, macOS, BSD). ``keep_existing``: leave a
    rex.config that already sets ``[tools] shell`` alone (the update path)."""
    out = out or sys.stdout
    if keep_existing and config_has_shell(install):
        print(f"shell: kept the setting in {Path(install) / CONFIG_NAME}", file=out)
        return None
    tools = posix_tools(**finders)
    if tools is None:
        print("shell: none found to record; ai-rex detects one at start (or set [tools] shell_path)", file=out)
        return None
    path = record(install, {"shell": tools["shell"], "shell_path": tools["shell_path"]})
    print(f"shell: {tools['shell_path']} ({tools['shell_label']}), recorded in {path}", file=out)
    return tools


# ------------------------------------------------------------------ run time

def apply_recorded_shell(config: Any, install: Optional[Path], err: Any = None,
                         isfile: Callable[[str], bool] = os.path.isfile,
                         ps_finder: Optional[Callable[[], Optional[tuple[str, str]]]] = None) -> Optional[str]:
    """Use the shell recorded in the older ``<install>/ai-rex.json`` when nothing else chose one (Windows).

    Call only when no ``--shell``, ``AI_REX_SHELL``, config ``tools.shell`` or rex.config ``[tools] shell`` is
    set. Returns the kind used,
    or None (no record). A recorded path that is gone: one stderr line and PowerShell for this run.
    """
    tools = read_settings(install).get("tools")
    if not isinstance(tools, dict) or tools.get("shell") not in ("bash", "powershell", "cmd"):
        return None
    kind: str = tools["shell"]
    path = str(tools.get("shell_path") or "")
    if path and isfile(path):
        config.set("tools.shell", kind)
        config.set("tools.shell_path", path)
        return kind
    print(f"ai-rex: recorded shell {path or kind} not found; run install again or use --shell",
          file=err or sys.stderr)
    found = (ps_finder or (lambda: find_choice_path("powershell")))()
    config.set("tools.shell", "powershell")
    if found:
        config.set("tools.shell_path", found[0])
    return "powershell"


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="install.cmd", description="Detect and record the shell ai-rex uses")
    parser.add_argument("dest", type=Path, help="the ai-rex install folder")
    parser.add_argument("--shell", choices=CHOICES, default=None,
                        help="record this shell without asking (default: Git Bash if found, else ask)")
    args = parser.parse_args(argv)
    if not (args.dest / ".ai-rex-install").is_file():
        print(f"refusing: {args.dest} holds no ai-rex install", file=sys.stderr)
        return 1
    if os.name != "nt":
        setup_posix(args.dest)
        return 0
    setup(args.dest, args.shell)
    return 0


if __name__ == "__main__":
    sys.exit(main())
