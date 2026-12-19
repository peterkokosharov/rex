# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Helpers of ``install_ai_rex.py`` (loaded by path): the vendored inventory copy, the final machine scan, and the
note about an older YAML config."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

DISCOVER_TIMEOUT = 120.0  # seconds for the final `rex auto`; the install never waits longer


def copy_inventory(root: Path, lib: Path, ignore) -> None:
    """machine-inventory (pinned, unmodified, vendor/inventory) -> lib/inventory."""
    if (root / "vendor" / "inventory").is_dir():
        shutil.copytree(root / "vendor" / "inventory", lib / "inventory", ignore=ignore)


def discover(dest: Path, timeout: float = DISCOVER_TIMEOUT) -> str:
    """Final step: ``rex auto`` once, so the inventory exists from the first start. Never fails the install: any
    problem (timeout, error) is returned as a one-line note. Never touches the network or the machine."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "PYTHONPATH"))}
    env["PYTHONPATH"] = str(dest / "lib")
    try:
        done = subprocess.run([sys.executable, "-P", "-m", "ai_runtime_rex.cli.launch", "auto"], cwd=dest, env=env,
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout,
                              **({"creationflags": 0x08000000} if sys.platform == "win32" else {}))
    except (OSError, subprocess.SubprocessError) as exc:
        return f"machine scan skipped ({type(exc).__name__}); run `rex auto` later"
    tail = [ln for ln in done.stdout.splitlines() if ln.startswith(("saved to the inventory", "not saved"))]
    return tail[-1] if done.returncode == 0 and tail else f"machine scan ended with code {done.returncode}; run `rex auto` later"


def legacy_config_note(home: Optional[Path] = None) -> Optional[str]:
    """A note when the older ~/.config/ai-rex/config.yaml exists (plain ai-rex no longer reads it)."""
    home = Path.home() if home is None else home
    old = home / ".config" / "ai-rex" / "config.yaml"
    if not old.is_file():
        return None
    return (f"note:      {old} (older ai-rex) is NOT read by the REPL or one-shot; they read rex.config in the\n"
            "           install folder. Only --jsonl / --acp without --config still read the YAML file.")
