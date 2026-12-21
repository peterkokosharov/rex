# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, opencode/iceman-free
# Licensed under MIT License
"""The ``rex`` command: one name for every mode. ``rex rt`` = the rexlib prompt, ``rex rt ARGS`` = ai-rex,
``rex auto`` (= ``rex autodiscovery``: finds the tools on this machine, saves them to the inventory), ``rex cli`` (the terminal UI; needs a terminal and py-vision-free, else a clear error), ``rex web`` (the browser UI, :mod:`ai_runtime_rex.web`), ``rex ui``
(planned, "not implemented yet"), ``rex wizard`` and ``rex llmproxy`` and ``rex mcp-server`` (planned), ``rex doctor`` (which modes work here and why), ``rex sysinfo`` (quick check of this machine: where rex runs plus the inventory view; ``--json``), ``rex`` /
``rex help [MODE]`` / ``rex MODE --help`` (help for every mode, with its status).

The launchers ``rex`` / ``rex.cmd`` send a bare ``rt`` to ``python -m ai_runtime_rex.rt``, ``rt ARGS`` straight to
``python -m runtime`` (so the output is exactly ai-rex's) and every other word here. Nothing is imported at module load except the standard library; the TUI is
loaded only for ``rex cli``, the web server only for ``rex web``, the engine never (doctor asks ``ai-rex --show-config``
in a child process; rex web runs it as one child per page).
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, TextIO

from ai_runtime_rex.appkit.backend import display_url, probe, show_config  # UI-neutral; re-exported here

from . import paths

# The mode tables live in appkit.modes (one source for every front-end); re-exported here.
from ai_runtime_rex.appkit.modes import ALIASES, NOT_IMPLEMENTED, PLANNED, STATUS, canonical  # noqa: E402

USAGE = ("usage: rex [help [MODE] | rt [ARGS] | cli | auto [--quick] [--all] [--json] [--dry-run] [--section NAME] |"
         " wizard | ui | web | llmproxy [--port N] [--host H] | mcp-server [--port N] [--stdio] | doctor |"
         " sysinfo [--json] [--dry-run] [--section NAME] | --version]   (auto = autodiscovery)")
TUI_AVAILABLE = True  # the terminal UI (rex cli); hidden in 0.4.0, reopened 2026-12-13 (owner decision)
EXIT_USAGE = 2
KIKO_HINT = "start your backend (kiko listens on 127.0.0.1:4000) or set [backend] in rex.config"


@dataclass
class Machine:
    """What this machine offers the modes."""
    terminal: bool
    display: bool
    display_why: str
    toolkit: bool
    toolkit_why: str


def _is_tty(stream: Optional[TextIO]) -> bool:
    return stream is not None and hasattr(stream, "isatty") and stream.isatty()


def display_present(environ: Mapping[str, str], platform: str) -> tuple[bool, str]:
    """(present, why). Windows and macOS always have a desktop; elsewhere DISPLAY or WAYLAND_DISPLAY must be set."""
    if platform == "win32":
        return True, "Windows desktop"
    if platform == "darwin":
        return True, "macOS desktop"
    for name in ("WAYLAND_DISPLAY", "DISPLAY"):
        if environ.get(name):
            return True, f"{name}={environ[name]}"
    return False, "neither DISPLAY nor WAYLAND_DISPLAY is set"


def toolkit_present() -> tuple[bool, str]:
    """(present, why) for the text-UI toolkit, without importing it."""
    if paths.toolkit_dir().is_dir():
        return True, f"vendored in {paths.toolkit_dir()}"
    if importlib.util.find_spec(paths.TOOLKIT) is not None:
        return True, "installed in this Python"
    return False, f"not in {paths.toolkit_dir()} and not installed in this Python"


def look(environ: Optional[Mapping[str, str]] = None, stdin: Optional[TextIO] = None,
         stdout: Optional[TextIO] = None, platform: Optional[str] = None) -> Machine:
    """Inspect this machine (no network)."""
    env = os.environ if environ is None else environ
    display, display_why = display_present(env, platform or sys.platform)
    toolkit, toolkit_why = toolkit_present()
    terminal = _is_tty(stdin or sys.stdin) and _is_tty(stdout or sys.stdout)
    return Machine(terminal, display, display_why, toolkit, toolkit_why)


def modes(m: Machine) -> list[tuple[str, bool, str]]:
    """(mode, works, why) for rt, cli, ui and web on machine M."""
    if not m.terminal:
        cli = (False, "no terminal here (stdin/stdout are not a TTY); use rex rt in pipes and scripts")
    elif not m.toolkit:
        cli = (False, "needs py-vision-free: " + m.toolkit_why)
    else:
        cli = (True, "terminal present, py-vision-free found")
    ui_why = NOT_IMPLEMENTED + ("" if m.display else "; and no display here: use rex rt")
    return [("rt", True, "the ai-rex engine; works everywhere, also in pipes and scripts"),
            ("cli", *cli[:1], cli[1] + ("; chat works, some menus are not implemented yet" if cli[0] else "")),
            ("autodiscovery", True, "rex auto: finds the tools on this machine, saves them to the inventory"),
            ("wizard", False, NOT_IMPLEMENTED),
            ("ui", False, ui_why),
            ("web", True, "the browser UI on 127.0.0.1 (rex web --help); any browser on this machine"),
            ("llmproxy", False, NOT_IMPLEMENTED), ("mcp-server", False, NOT_IMPLEMENTED),
            ("doctor", True, "this report"), ("sysinfo", True, "quick check of this machine, updates the inventory"),
            ("help", True, "this text")]


def version() -> str:
    from ai_runtime_rex import __version__
    return __version__


def help_text(m: Machine) -> str:
    from . import helptext
    return helptext.overview(m, version())


def _banner(rows: dict[str, str] | None = None) -> str:
    """The rex start banner (like ``rex rt``). Model and backend come from the config file directly (no
    subprocess, so ``rex help`` stays fast); ``rows`` (``--show-config`` rows) win when a caller has them."""
    from ai_runtime_rex.appkit.engine_child import backend_label
    from ai_runtime_rex.appkit.uiconfig import config_summary
    from ai_runtime_rex.rt.banner import start_banner
    rows = rows or {}
    summary = config_summary()
    model = (rows.get("model") or summary["model"]).split()[0]
    base = (rows.get("base_url") or summary["base_url"]).split()[0]
    return start_banner(version(), model, backend_label(base))


def _row(name: str, ok: bool, why: str) -> str:
    return f"  {name:<15} {'yes' if ok else 'no '}  {why}"


def doctor_lines(m: Machine, rows: dict[str, str], error: str,
                 prober: Callable[[str], tuple[bool, str]] = probe) -> list[str]:
    """The report of ``rex doctor`` for machine M and the ``--show-config`` ROWS."""
    lines = [f"rex doctor: rex {version()}, Python {sys.version.split()[0]} ({sys.executable})",
             _row("terminal", m.terminal, "stdin and stdout are a terminal" if m.terminal
                  else "stdin or stdout is not a terminal (pipe, script or IDE run window)"),
             _row("display", m.display, m.display_why),
             _row("py-vision-free", m.toolkit, m.toolkit_why)]
    config = rows.get("config", "").removeprefix("file").strip()  # "config file   <path or none>  (origin)"
    if error:
        lines.append(_row("config", False, f"ai-rex --show-config failed: {error}"))
    else:
        found = bool(config) and not config.startswith("none")
        lines.append(_row("config", found, " ".join(config.split()) or "no answer from ai-rex"))
    base_url = rows.get("base_url", "").split()[0] if rows.get("base_url") else ""
    if base_url:
        ok, detail = prober(base_url)
        lines.append(_row("backend", ok, detail if ok else f"{detail}; {KIKO_HINT}"))
    else:
        lines.append(_row("backend", False, "no base_url known; " + KIKO_HINT))
    if rows.get("skip_permissions"):
        lines.append("  PERMISSIONS OFF: " + " ".join(rows["skip_permissions"].split()))
    lines.append("modes:")
    lines += mode_lines(m)
    return lines


def mode_lines(m: Machine) -> list[str]:
    """The ``modes:`` rows shared by ``rex doctor``, ``rex help`` and the ``/doctor`` of rex rt."""
    return [f"  rex {name:<6} {'works' if ok else 'no: ' + why}" for name, ok, why in modes(m)]


def _run_rt(args: list[str]) -> int:
    """``rex rt`` reached through Python (the launchers normally go to the module directly): no arguments = the
    rexlib prompt, else ai-rex."""
    import runpy
    sys.argv = [sys.argv[0], *args]
    bare = args in ([], [""])  # `rex rt ""` = `rex rt`, as in the launchers
    runpy.run_module("ai_runtime_rex.rt" if bare else "runtime", run_name="__main__", alter_sys=True)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    """Run ``rex``; returns the exit code."""
    from rexlib.privilege import refuse_if_elevated
    refuse_if_elevated()  # rex never runs as root / Administrator
    args = sys.argv[1:] if argv is None else argv
    word = args[0] if args else "help"
    if word in ("help", "-h", "--help"):
        from . import helptext
        print(_banner())
        return helptext.main(args[1:], look(), version())
    word = canonical(word)
    if len(args) == 2 and args[1] in ("-h", "--help") and word not in ("rt", "web") and word in STATUS:  # rt and web print their own --help
        return main(["help", word])
    if word in ("--version", "-V", "version"):
        print(f"rex {version()}")
        return 0
    if word == "doctor":
        rows, error = show_config()
        print(_banner(rows))
        print("\n".join(doctor_lines(look(), rows, error)))
        return 0
    if word == "sysinfo":
        from . import sysinfo
        if "--json" not in args[1:]:
            print(_banner())
        return sysinfo.main(args[1:])
    if word == "autodiscovery":
        from ai_runtime_rex.appkit import autodiscovery
        return autodiscovery.main(args[1:])
    if word == "cli":
        from . import main as tui  # a missing terminal or py-vision-free is reported there, with exit 2 / 3
        return tui.main(args[1:])
    if word == "web":
        from ai_runtime_rex.web.__main__ import main as web_main
        return web_main(args[1:])
    if word in PLANNED:
        print(f"rex {word}: {NOT_IMPLEMENTED} (planned: {PLANNED[word]})", file=sys.stderr)
        return EXIT_USAGE
    if word == "rt":
        return _run_rt(args[1:])
    print(USAGE, file=sys.stderr)
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
