# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Test driver (not a test): run ``rex web``'s serve() with the fake rex, start one page's child that starts a
grandchild, print {"child": pid, "grandchild": pid} on stdout, and keep serving until a signal stops it.

Usage: python serve_driver.py REX_SOURCE_ROOT WORKSPACE"""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from ai_runtime_rex.web import __main__ as web_main  # noqa: E402

FAKE_REX = str(Path(__file__).resolve().parent / "fake_rex")
WS = sys.argv[2]


def start_page(info):
    srv = info["server"]

    def go():
        ses = srv.new_session()
        ses.start(srv.cfg, "", "", WS, {"rex_root": FAKE_REX})
        time.sleep(0.5)
        ses.chat("spawn")
        end = time.monotonic() + 30
        while time.monotonic() < end:
            finals = [e for _, e, _ in list(ses.events) if e.get("type") == "final"]
            if finals:
                print(finals[-1]["text"], flush=True)
                return
            time.sleep(0.05)
    threading.Thread(target=go, daemon=True).start()


cfg = web_main.build_config(web_main.parse_args(["--port", "0", "--workspace", WS]), environ={})
sys.exit(web_main.serve(cfg, False, sys.stderr, ready=start_page, rex_root=FAKE_REX))
