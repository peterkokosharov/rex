# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The ``rex`` command: one name for every mode. ``rex rt`` = the rexlib prompt, ``rex rt ARGS`` = ai-rex,
``rex cli`` (the terminal UI: hidden in 0.4.0, prints "not available"), ``rex ui`` (not built yet), ``rex web`` (the
browser UI, :mod:`ai_runtime_rex.web`), ``rex doctor`` (which modes work here
and why), ``rex sysinfo`` (where this rex runs: ``rexlib.container`` with sources; ``--json``), ``rex`` /
``rex help`` (short help).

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

from . import paths

USAGE = "usage: rex [help | doctor | sysinfo [--json] | rt ARGS | web [OPTIONS] | --version]"
NOT_BUILT = "rex {mode}: not built yet; use rex rt"
TUI_AVAILABLE = False  # the terminal UI (rex cli) is a mockup (dialogs do not work, no chat): not shipped in 0.4.0
TUI_HIDDEN = "rex cli: not available in this release, use `rex rt`"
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
    ui_why = "not built yet" + ("" if m.display else "; and no display here: use rex rt")
    shown = [("rt", True, "the ai-rex engine; works everywhere, also in pipes and scripts")]
    if TUI_AVAILABLE:
        shown.append(("cli", *cli))
    web = (True, "the browser UI on 127.0.0.1 (rex web --help); any browser on this machine")
    return shown + [("ui", False, ui_why), ("web", *web)]


def version() -> str:
    from ai_runtime_rex import __version__
    return __version__


def help_text(m: Machine) -> str:
    lines = [f"rex {version()}: one command for every ai-rex mode", USAGE, "",
             "  rex rt        the interactive prompt (rexlib.cli: /help /tools /cost /model /quit)",
             "  rex rt ARGS   the ai-rex engine, exactly like \"ai-rex ARGS\" (rex rt --help for its options)",
             "  rex ui        the desktop window (not built yet)",
             "  rex web       the browser UI on 127.0.0.1 (rex web --help for its options)",
             "  rex doctor    which modes work on this machine and why",
             "  rex sysinfo   where this rex runs (OS, host app, container, channel) and why; --json",
             "  rex help      this text", "", "modes here:"]
    lines += [f"  {name:<4} {'yes' if ok else 'no '}  {why}" for name, ok, why in modes(m)]
    return "\n".join(lines)


def show_config(timeout: float = 60.0) -> tuple[dict[str, str], str]:
    """Rows of ``ai-rex --show-config`` (first word -> rest of the row) and an error text ('' when it ran)."""
    try:
        r = subprocess.run([sys.executable, "-P", "-m", "runtime", "--show-config"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return {}, str(exc)
    rows: dict[str, str] = {}
    for line in r.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if line.startswith("  ") and len(parts) == 2:
            rows.setdefault(parts[0], parts[1])
    return rows, ("" if r.returncode == 0 else (r.stderr.strip() or f"exit code {r.returncode}"))


def display_url(url: str) -> str:
    """URL for printing: scheme://host:port/path only (no user:password@, no query or fragment)."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        port = u.port
    except ValueError:
        return url.rpartition("@")[2] if "@" in url else url
    if not u.scheme or not host:
        return url.rpartition("@")[2] if "@" in url else url
    host = f"[{host}]" if ":" in host else host
    return f"{u.scheme}://{host}{f':{port}' if port is not None else ''}{u.path}"


def probe(base_url: str, timeout: float = 3.0) -> tuple[bool, str]:
    """(reachable, detail) for ``<base_url without /v1>/health``. Any HTTP answer counts: a server is there."""
    import urllib.error
    import urllib.request
    from urllib.parse import urlsplit
    u = urlsplit(base_url)
    if u.scheme not in ("http", "https") or not u.netloc:
        return False, f"{display_url(base_url)!r} is not an http(s) URL"
    path = u.path.rstrip("/").removesuffix("/v1")
    url = display_url(f"{u.scheme}://{u.netloc}{path}/health")  # /health needs no credentials; never print them
    local = (u.hostname or "") in ("localhost", "::1") or (u.hostname or "").startswith("127.")
    opener = urllib.request.build_opener(*([urllib.request.ProxyHandler({})] if local else []))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return True, f"HTTP {resp.status} from {url}"
    except urllib.error.HTTPError as exc:
        return True, f"HTTP {exc.code} from {url}, the server answers"
    except (OSError, ValueError) as exc:
        return False, f"{url}: {getattr(exc, 'reason', exc)}"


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
    lines += [f"  rex {name:<4} {'works' if ok else 'no: ' + why}" for name, ok, why in modes(m)]
    return lines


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
    args = sys.argv[1:] if argv is None else argv
    word = args[0] if args else "help"
    if word in ("help", "-h", "--help"):
        print(help_text(look()))
        return 0
    if word in ("--version", "-V", "version"):
        print(f"rex {version()}")
        return 0
    if word == "doctor":
        rows, error = show_config()
        print("\n".join(doctor_lines(look(), rows, error)))
        return 0
    if word == "sysinfo":
        from . import sysinfo
        return sysinfo.main(args[1:])
    if word == "cli":
        if not TUI_AVAILABLE:
            print(TUI_HIDDEN, file=sys.stderr)
            return EXIT_USAGE
        from . import main as tui
        return tui.main()
    if word == "web":
        from ai_runtime_rex.web.__main__ import main as web_main
        return web_main(args[1:])
    if word == "ui":
        print(NOT_BUILT.format(mode=word), file=sys.stderr)
        return EXIT_USAGE
    if word == "rt":
        return _run_rt(args[1:])
    print(USAGE, file=sys.stderr)
    return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
