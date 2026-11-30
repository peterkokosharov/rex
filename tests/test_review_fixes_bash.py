# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: claude-sonnet-5-5
# Licensed under MIT License

"""Opus review 2026-11-30 #8 (timeout bounds), #10 (stale shell_path), #12 (secret scrub)."""

from __future__ import annotations

from ai_runtime_rex.core.tools.bash import resolve_shell, scrubbed_env
from ai_runtime_rex.core.tools.bash_util import MAX_TIMEOUT, MIN_TIMEOUT, clamp_timeout


def test_timeout_is_clamped_and_never_raises():
    assert clamp_timeout(None) == 30.0 and clamp_timeout("abc") == 30.0 and clamp_timeout(float("nan")) == 30.0 and clamp_timeout(float("inf")) == MAX_TIMEOUT
    assert clamp_timeout(-5) == MIN_TIMEOUT and clamp_timeout(0) == MIN_TIMEOUT
    assert clamp_timeout(10**9) == MAX_TIMEOUT and clamp_timeout("45") == 45.0 and clamp_timeout(600) == 600.0


def test_null_timeout_runs_the_command(tmp_path, monkeypatch):
    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.tools.bash import BashTool
    monkeypatch.chdir(tmp_path)
    tool = BashTool(Config({"cli": {"unsafe_local_tools": True}}))
    res = tool._exec_local(command="echo hi", timeout=None)
    assert res["exit_code"] == 0 and "hi" in res["stdout"]


def test_stale_powershell_path_is_not_used_as_bash():
    ps = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    sh = resolve_shell("bash", nt=True, bash=lambda: r"C:\Git\bin\bash.exe", path=ps, isfile=lambda p: True)
    assert sh is not None and sh.path == r"C:\Git\bin\bash.exe"
    exact = resolve_shell("powershell", nt=True, path=ps, isfile=lambda p: True)
    assert exact is not None and exact.path == ps
    ok = resolve_shell("bash", nt=True, path=r"C:\Git\bin\bash.exe", isfile=lambda p: True)
    assert ok is not None and ok.path == r"C:\Git\bin\bash.exe"


def test_secret_scrub_covers_pass_and_pwd_suffixes():
    base = {"DB_PASS": "x", "SMTP_PASS": "x", "APP_PWD": "x", "PWD": "/w", "OLDPWD": "/o", "PATH": "/bin"}
    env = scrubbed_env(base)
    assert env == {"PWD": "/w", "OLDPWD": "/o", "PATH": "/bin"}
