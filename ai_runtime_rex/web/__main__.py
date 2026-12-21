# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""``rex web [--port N] [--workspace DIR] [--model M] [--base-url URL] [--local-tools] [--open] [--config FILE]``
(also ``python -m ai_runtime_rex.web``): start the browser UI on 127.0.0.1 and print its start link.

Ctrl+C, Ctrl+Break, SIGTERM or SIGHUP stops the server and every rex child (and their children). A browser is opened
only with ``--open``.

Windows, closed console window: Python gets CTRL_CLOSE_EVENT with only a few seconds before the process is ended,
which may not be enough for the orderly stop. That case relies on the job objects (rexproc): every child, and
everything it starts, is in a job with KILL_ON_JOB_CLOSE, and the job handles close when rex web's process ends.
"""
import argparse
import logging
import os
import signal
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, TextIO

from ai_runtime_rex.web import __version__, config
from ai_runtime_rex.web.rexproc import RexError, check_endpoint
from ai_runtime_rex.web.server import WebServer, engine_warning


EPILOG = "The start link works once for 120 s. Press Enter in this console for a fresh link."


def watch_console(srv: WebServer, stdin: TextIO, out: TextIO) -> None:
    """Every line (Enter) typed in the console prints a fresh start link; ends at end of input."""
    for _ in stdin:
        print("Open: %s" % srv.start_link(), file=out, flush=True)


def parse_args(argv: Optional[list[str]] = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="rex web", description="rex web: the browser UI of rex (127.0.0.1 only)",
                                 epilog=EPILOG)
    ap.add_argument("--port", help="port on 127.0.0.1 (default 4100; 0 = any free port)")
    ap.add_argument("--workspace", help="folder rex works in (absolute; default: the current folder)")
    ap.add_argument("--model", help="model for new chats (default: rex's own)")
    ap.add_argument("--base-url", dest="base_url", help="OpenAI-compatible endpoint (default: rex's own)")
    ap.add_argument("--local-tools", dest="local_tools", action="store_true", default=None,
                    help="tools run on this machine without the Docker guard")
    ap.add_argument("--open", action="store_true", help="open the start link in the default browser")
    ap.add_argument("--config", help="rex-web.config to read (absolute path)")
    ap.add_argument("--verbose", action="store_true", help="log every request")
    ap.add_argument("--version", action="version", version="rex web " + __version__)
    return ap.parse_args(argv)


def build_config(args: argparse.Namespace, environ: Optional[Mapping[str, str]] = None) -> config.Config:
    """The web settings from the flags over rex-web.config / REX_WEB_*. Raises ConfigError (message for the user)."""
    overrides = {"port": args.port, "workspace": args.workspace, "model": args.model, "endpoint": args.base_url,
                 "local_tools": args.local_tools}
    cfg = config.load(args.config, environ, overrides)
    if cfg.endpoint:
        try:
            cfg.endpoint = check_endpoint(cfg.endpoint)
        except RexError as exc:
            raise config.ConfigError("--base-url: %s" % exc) from None
    ws = Path(cfg.workspace or os.getcwd()).expanduser()
    if not ws.is_absolute() or not ws.is_dir():
        raise config.ConfigError("workspace must be an existing absolute folder: %s" % cfg.workspace)
    cfg.workspace = str(ws.resolve())
    return cfg


def open_browser(url: str, wanted: bool) -> None:
    """Open the start link only when asked for (``--open``); tests and scripts never get a window."""
    if wanted:
        webbrowser.open(url)


def _on_signals(srv: WebServer) -> None:
    def bye(signum: int, frame: Any) -> None:  # a closed terminal or a kill: stop serving; children stop below
        threading.Thread(target=srv.shutdown, daemon=True).start()
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), bye)
            except (ValueError, OSError):  # not the main thread (tests) or not allowed here
                pass


def serve(cfg: config.Config, wanted_open: bool, out: TextIO,
          ready: Optional[Callable[[dict[str, Any]], None]] = None, rex_root: Optional[str] = None) -> int:
    """Run the server until Ctrl+C / shutdown, then stop every rex child. ``ready({"server": srv})`` is called once
    it listens (tests)."""
    try:
        srv = WebServer(cfg, rex_root=rex_root)
    except OSError as exc:
        print("rex web: cannot listen on 127.0.0.1:%d: %s" % (cfg.port, exc.strerror), file=sys.stderr)
        return 1
    srv.watch()
    where = (" (config %s)" % cfg.source) if cfg.source else ""
    print("rex web %s on 127.0.0.1:%d, workspace %s%s" % (__version__, srv.port, cfg.workspace, where), file=out)
    link = srv.start_link()
    print("Open: %s" % link, file=out, flush=True)
    if not srv.merman:
        print("merman-cli not found: mermaid blocks stay as code (set MERMAN_HOME or PATH)", file=out)
    if cfg.skip_permissions:
        print("rex web: permissions OFF: commands and writes run without asking (web.skip_permissions)", file=out)
    warn = engine_warning(cfg)
    if warn:
        print("rex web: " + warn, file=out)
    if sys.stdin is not None and sys.stdin.isatty():
        print("(press Enter for a fresh link)", file=out, flush=True)
        threading.Thread(target=watch_console, args=(srv, sys.stdin, out), daemon=True).start()
    open_browser(link, wanted_open)
    _on_signals(srv)
    if ready is not None:
        ready({"server": srv})
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.close_all()
        srv.server_close()
    return 0


def main(argv: Optional[list[str]] = None, environ: Optional[Mapping[str, str]] = None) -> int:
    from rexlib.privilege import refuse_if_elevated
    refuse_if_elevated()  # rex never runs as root / Administrator
    args = parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="rex web: %(message)s")
    try:
        cfg = build_config(args, environ)
    except config.ConfigError as exc:
        print("rex web: %s" % exc, file=sys.stderr)
        return 2
    return serve(cfg, bool(args.open), sys.stdout)


if __name__ == "__main__":
    sys.exit(main())
