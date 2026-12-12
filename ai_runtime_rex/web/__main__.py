# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License
"""Command line: python -m ai_runtime_rex.web [--config FILE] [--port N] [--open]"""
import argparse
import logging
import signal
import sys
import threading
import webbrowser
from typing import Any, Optional

from ai_runtime_rex.web import __version__, config
from ai_runtime_rex.web.server import WebServer


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="rex web", description="rex web - a browser window for the rex agent")
    ap.add_argument("--config", help="rex-web.config to read (absolute path)")
    ap.add_argument("--port", help="port on 127.0.0.1 (default 4100; 0 = any free port)")
    ap.add_argument("--open", action="store_true", help="open the start link in the default browser")
    ap.add_argument("--verbose", action="store_true", help="log every request")
    ap.add_argument("--version", action="version", version="rex web " + __version__)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="rex web: %(message)s")
    try:
        cfg = config.load(args.config, overrides={"port": args.port})
    except config.ConfigError as exc:
        print("rex web: %s" % exc, file=sys.stderr)
        return 2
    try:
        srv = WebServer(cfg)
    except OSError as exc:
        print("rex web: cannot listen on 127.0.0.1:%d: %s" % (cfg.port, exc.strerror), file=sys.stderr)
        return 1
    srv.watch()
    print("rex web %s on 127.0.0.1:%d%s" % (__version__, srv.port, (" (config %s)" % cfg.source) if cfg.source else ""))
    print("Open: %s" % srv.url, flush=True)
    if not srv.merman:
        print("merman-cli not found: mermaid blocks stay as code (set MERMAN_HOME or PATH)")
    if args.open:
        webbrowser.open(srv.url)

    def bye(signum: int, frame: Any) -> None:   # a closed terminal or a kill: stop serving, then the rex processes are stopped below
        threading.Thread(target=srv.shutdown, daemon=True).start()
    for name in ("SIGTERM", "SIGHUP", "SIGBREAK"):
        if hasattr(signal, name):
            try:
                signal.signal(getattr(signal, name), bye)
            except (ValueError, OSError):
                pass
    try:
        srv.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        srv.close_all()
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
