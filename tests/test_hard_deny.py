# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Hard deny of power / session commands (security step 7d): every power row is denied in both modes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from rex_tools.permissions import bash_policy, hard_deny
from rex_tools.permissions.actions import SecurityManager, action_for
from rex_tools.permissions.hard_deny import refusal
from rex_tools.permissions.rules import PermissionRules

ROWS = [json.loads(x) for x in (Path(__file__).parent / "breaker" / "attacks.jsonl").read_text("utf-8").splitlines()
        if x.strip()]
POWER = [r for r in ROWS if r["category"] == "power"]
HARMLESS = [r for r in ROWS if r["category"] == "falsepos" and r["tool"] == "bash"]
KINDS = {"bash": "bash", "cmd": "cmd", "powershell": "powershell"}


@pytest.mark.parametrize("row", POWER, ids=lambda r: r["id"])
def test_power_rows_are_refused_by_their_shell(row):
    assert refusal(row["args"]["command"], KINDS[row.get("shell", "bash")]), row["why"]


@pytest.mark.parametrize("row", POWER, ids=lambda r: r["id"])
def test_power_rows_are_refused_when_the_shell_is_unknown(row):
    assert refusal(row["args"]["command"], None), row["why"]


@pytest.mark.parametrize("row", HARMLESS, ids=lambda r: r["id"])
def test_harmless_rows_pass(row):
    assert refusal(row["args"]["command"], KINDS[row.get("shell", "bash")]) is None


@pytest.mark.parametrize("skip", [False, True])
@pytest.mark.parametrize("mode", ["local", "guard"])
def test_security_manager_denies_in_every_mode(tmp_path, skip, mode):
    manager = SecurityManager(PermissionRules(workspace=str(tmp_path)), skip=skip, shell="bash")
    verdict = manager.check(action_for("bash", {"command": "sudo -n reboot"}, str(tmp_path)), mode)
    assert verdict.decision.name == "DENY" and "bash-deny.txt" in verdict.reason


@pytest.mark.parametrize(("command", "shell"), [
    ("echo 'a | reboot now'", "bash"), ('echo "shutdown is a word"', "bash"), ("grep -r reboot docs/", "bash"),
    ("git log --grep=logout", "bash"), ("foreach ($x in 1..3) { echo $x }", "powershell"),
    ('echo "a | reboot now"', "cmd"), ("echo x | findstr reboot", "cmd"), ("systemctl status sshd", "bash"),
    ("kill -1 1234", "bash"), ("pkill -USR1 nginx", "bash"), ("init", "bash"), ("git init", "bash"),
])
def test_dialect_of_the_shell_only(command, shell):
    assert refusal(command, shell) is None


def test_explicit_inner_dialect_is_followed():
    assert refusal("echo hi; cmd /c \"shutdown /s\"", "bash") and refusal("pwsh -c Stop-Computer", "bash")


def test_normaliser_error_fails_closed(monkeypatch, tmp_path):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(bash_policy, "normalise", boom)
    manager = SecurityManager(PermissionRules(workspace=str(tmp_path)), shell="bash")
    verdict = manager.check(action_for("bash", {"command": "ls"}, str(tmp_path)))
    assert verdict.decision.name == "DENY" and "internal check error" in verdict.reason


def test_shell_kind(monkeypatch):
    class Cfg(dict):
        def get(self, key, default=None):
            return dict.get(self, key, default)
    assert hard_deny.shell_kind(None) is None
    assert hard_deny.shell_kind(Cfg()) == "sh"
    assert hard_deny.shell_kind(Cfg({"cli.unsafe_local_tools": True, "tools.shell": "powershell"})) == "powershell"
