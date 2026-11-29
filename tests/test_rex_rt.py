# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex rt ARGS`` runs exactly what ``ai-rex ARGS`` runs: same stdout, stderr and exit code, stdin passed through.
Checked through the checkout launchers (cmd and PowerShell on Windows, sh elsewhere). ``rex rt`` never loads the
TUI code; an unknown first word prints one usage line and exits 2."""
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
WIN = sys.platform == "win32"
USAGE = "usage: rex [help | doctor | sysinfo [--json] | rt ARGS | cli | ui | web | --version]"


def _env():
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("AI_REX_", "PYTHONPATH"))}


def _closed_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _launcher(name):
    return ROOT / (name + ".cmd" if WIN else name)


def _run(argv, cwd, stdin=None):
    r = subprocess.run(argv, cwd=cwd, input=stdin, capture_output=True, text=True, env=_env(), timeout=120)
    return r.returncode, r.stdout, r.stderr


def _direct(name, args):
    if WIN:
        return [str(_launcher(name)), *args]
    return ["sh", str(_launcher(name)), *args]


def _powershell():
    return shutil.which("pwsh") or shutil.which("powershell")


def _via_powershell(name, args):
    quoted = " ".join("'" + a.replace("'", "''") + "'" for a in args)
    return [_powershell(), "-NoProfile", "-NonInteractive", "-Command",
            f"& '{_launcher(name)}' {quoted}; exit $LASTEXITCODE"]


CASES = [["--help"], ["--version"], ["--bogus"]]


@pytest.mark.parametrize("args", CASES, ids=["help", "version", "bad-flag"])
def test_rex_rt_matches_ai_rex(tmp_path, args):
    expected = _run(_direct("ai-rex", args), tmp_path)
    assert _run(_direct("rex", ["rt", *args]), tmp_path) == expected
    if expected[0] == 0:
        assert expected[1].strip()


def test_rex_rt_pipes_stdin_like_ai_rex(tmp_path):
    args = ["-i", "summarise", "--no-tools", "--timeout", "2", "--base-url", f"http://127.0.0.1:{_closed_port()}"]
    expected = _run(_direct("ai-rex", args), tmp_path, stdin="piped text\n")
    assert expected[0] != 0 and "cannot connect" in expected[2]
    assert _run(_direct("rex", ["rt", *args]), tmp_path, stdin="piped text\n") == expected


@pytest.mark.skipif(not WIN or not _powershell(), reason="PowerShell check is for Windows")
@pytest.mark.parametrize("args", CASES, ids=["help", "version", "bad-flag"])
def test_rex_rt_matches_ai_rex_from_powershell(tmp_path, args):
    expected = _run(_via_powershell("ai-rex", args), tmp_path)
    assert _run(_via_powershell("rex", ["rt", *args]), tmp_path) == expected


@pytest.mark.skipif(not WIN, reason="cmd and PowerShell name lookup is Windows only")
@pytest.mark.parametrize("shell", ["cmd", "powershell"])
def test_typed_in_the_checkout_folder_finds_rex_cmd(shell):
    """What the owner types in an IDE terminal: ``.\\rex rt --version`` must reach rex.cmd, not the sh script."""
    if shell == "cmd":
        argv = ["cmd", "/d", "/c", r".\rex rt --version"]
    elif _powershell():
        argv = [_powershell(), "-NoProfile", "-NonInteractive", "-Command", r".\rex rt --version; exit $LASTEXITCODE"]
    else:
        pytest.skip("no PowerShell")
    expected = _run(_direct("ai-rex", ["--version"]), ROOT)
    assert _run(argv, ROOT) == expected


def test_unknown_word_prints_usage_and_exits_2(tmp_path):
    code, out, err = _run(_direct("rex", ["frobnicate"]), tmp_path)
    assert (code, out, err.strip()) == (2, "", USAGE)


def test_rt_does_not_load_the_tui():
    code = ("import sys, runtime; bad = sorted(m for m in sys.modules if m.startswith(('ai_runtime_rex.cli', "
            "'py_vision_free'))); print(bad)")
    env = _env()
    env["PYTHONPATH"] = str(ROOT)
    r = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, text=True, env=env, cwd=ROOT,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"
    for name in ("rex", "rex.cmd"):
        text = (ROOT / name).read_text(encoding="utf-8")
        rt_line = next(line for line in text.splitlines() if "'runtime'" in line and "run_module" in line
                       or "-m runtime" in line)
        assert "cli" not in rt_line
