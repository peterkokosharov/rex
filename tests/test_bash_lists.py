# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""The four levels of the bash allow / deny lists (security step 7g), the sticky ask under skip and the "always" answer."""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS, ALLOW_ONCE, DenyAsker, PermissionGate
from ai_runtime_rex.core.config import Config
from rex_tools.permissions import cmd_lists
from rex_tools.permissions.cmd_overrides import for_workspace
from rex_tools.permissions.actions import SecurityManager, action_for
from rex_tools.permissions.bash_policy import bash_verdict, cheap_unquote
from rex_tools.permissions.rules import PermissionRules

# (command, shell, level): 1 = denied word in the text -> ask; 2 = denied head -> deny; 3 = not allowed -> ask;
# 4 = allowed -> allow; "opaque" = cannot be followed (ask; deny under skip)
CASES = [
    ("grep reboot docs/", "bash", 1), ("git log --grep=shutdown", "bash", 1), ('echo "shutdown -h now"', "bash", 1),
    ("cat docs/shutdown.md", "bash", 1), ("echo id | grep su", "bash", 1), ("ls shutdown-test.sh", "bash", 4),
    ("reboot", "bash", 2), ("sudo ls", "bash", 2), ("ls; reboot", "bash", 2), ("echo hi | sudo tee x", "bash", 2),
    ("kill -9 -1", "bash", 2), ("kill 0", "bash", 2), ("kill -9 $$", "bash", 2), ("kill -s KILL -1", "bash", 2),
    ("systemctl poweroff", "bash", 2), ("systemctl isolate rescue.target", "bash", 2),
    ("taskkill /im python.exe", "bash", 2), ("dd if=x of=/dev/sda", "bash", 2), ("pkill -u 1000", "bash", 2),
    ("pkill python", "bash", 2), ("shutdown/s", "cmd", 2), ("Stop-Computer", "powershell", 2),
    ("Get-Process python | Stop-Process", "powershell", 2), ("sudo " * 4000 + "true", "bash", 2),
    ("make test", "bash", 3), ("python -c 1", "bash", 3), ("bash x.sh", "bash", 3), ("env ls", "bash", 3),
    ("xargs ls", "bash", 3), ("git push", "bash", 3), ("git commit -m x", "bash", 3), ("git init", "bash", 3),
    ("git -C /x log", "bash", 3), ("git log --ext-diff", "bash", 3), ("find . -delete", "bash", 3),
    ("find . -exec ls {} +", "bash", 3), ("rg --pre x foo", "bash", 3), ("sort -o x y", "bash", 3),
    ("kill 1234", "bash", 3), ("kill -1 1234", "bash", 3), ("pkill -USR1 myapp", "bash", 3),
    ("taskkill /pid 12345", "bash", 3), ("cat x | sh", "bash", 3), ("ls | xargs rm", "bash", 3),
    ("powershell Stop-Process -Id 5", "bash", 3), ("Get-ChildItem | Out-File x", "powershell", 3),
    ("ls -la", "bash", 4), ("git status", "bash", 4), ("git ls-files", "bash", 4), ("git diff", "bash", 4),
    ("git log --oneline -5", "bash", 4), ("grep -n TODO README.md", "bash", 4), ("cat a.txt | grep x | wc -l", "bash", 4),
    ("ls 2>/dev/null", "bash", 4), ("find . -name '*.py'", "bash", 4), ("echo hello", "bash", 4), ("pwd", "bash", 4),
    ("dir /s", "cmd", 4), ("type README.md", "cmd", 4), ("Get-ChildItem", "powershell", 4),
    ("cat ~/notes.txt", "bash", 3), ("cat ../x", "bash", 3), ("ls > out.txt", "bash", 3),
    ("LD_PRELOAD=x ls", "bash", 3), ("cat $HOME/x", "bash", 3), ("grep -r x /", "bash", 3), ("cat .env", "bash", 3),
    ("grep -r password .", "bash", 3), ("echo $(date)", "bash", "opaque"), ("{re,}boot", "bash", "opaque"),
    ("%X% arg", "bash", "opaque"), ("&(Get-Command Stop-Comp*)", "powershell", "opaque"),
]
DECISION = {1: "ask", 2: "deny", 3: "ask", 4: "allow", "opaque": "ask"}


@pytest.fixture(autouse=True)
def fresh_lists():
    cmd_lists.shipped.cache_clear()
    yield
    cmd_lists.shipped.cache_clear()


@pytest.mark.parametrize(("command", "shell", "level"), CASES, ids=[c[0][:30] for c in CASES])
def test_levels(tmp_path, command, shell, level):
    ws = tmp_path / "ws"  # the test HOME is inside tmp_path: keep it outside the workspace
    ws.mkdir()
    (ws / "key.pem").write_text("x\n", encoding="utf-8")  # 7q: a recursive read asks when the files it reaches hold a secret
    verdict = bash_verdict(command, shell, cmd_lists.shipped(), str(ws))
    assert verdict.decision == DECISION[level], verdict
    assert verdict.opaque == (level == "opaque")


@pytest.mark.parametrize("skip", [False, True])
def test_security_manager_merge(tmp_path, skip):
    manager = SecurityManager(PermissionRules(workspace=str(tmp_path)), bash_asks=True, skip=skip, shell="bash", lists=True)

    def check(command):
        return manager.check(action_for("bash", {"command": command}, str(tmp_path)))
    assert check("ls -la").decision.name == "ALLOW"
    sticky = check("make test")
    assert sticky.decision.name == "ASK" and sticky.source == "list" and "allowed command list" in sticky.reason
    assert check("sudo ls").decision.name == "DENY"
    assert check("echo $(date)").decision.name == ("DENY" if skip else "ASK")


def test_cheap_unquote():
    assert cheap_unquote("R\\e'b'o^ot${IFS}x") == "reboot x"


def _gate(tmp_path, asker):
    data = {"cli": {"unsafe_local_tools": True, "skip_permissions": True},
            "permissions": {"audit_file": str(tmp_path / "audit.jsonl")}}
    return PermissionGate.from_config(Config(data), asker=asker, workspace=str(tmp_path), persist=False)


class Recorder:
    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def ask(self, request):
        self.asked.append(request)
        return self.answers.pop(0)


def test_sticky_ask_under_skip_goes_to_the_asker(tmp_path):
    asker = Recorder(ALLOW_ONCE, "deny")
    gate = _gate(tmp_path, asker)
    first, second = gate.check("bash", {"command": "make test"}), gate.check("bash", {"command": "make test"})
    assert first.allowed and not first.auto_allowed and not second.allowed
    assert len(asker.asked) == 2 and "'make' is not on rex's allowed command list" in asker.asked[0].reason
    ok = gate.check("bash", {"command": "ls"})
    assert ok.allowed and len(asker.asked) == 2  # allowed list: no question, also under skip


def test_sticky_ask_is_denied_by_a_headless_asker(tmp_path):
    gate = _gate(tmp_path, DenyAsker())
    assert not gate.check("bash", {"command": "make test"}).allowed
    assert gate.check("bash", {"command": "ls"}).allowed
    assert not gate.check("bash", {"command": "sudo ls"}).allowed


def test_always_answer_adds_one_plain_head_and_refuses_wrappers(tmp_path):
    asker = Recorder(ALLOW_ALWAYS, ALLOW_ALWAYS, ALLOW_ONCE, ALLOW_ONCE)
    gate = _gate(tmp_path, asker)
    assert gate.check("bash", {"command": "mytool test"}).allowed
    lists = for_workspace(str(tmp_path))
    assert not lists.extra  # 7p: "a" persists read-only heads only; mytool was a one-time yes
    assert gate.check("bash", {"command": "mytool all"}).allowed and len(asker.asked) == 2  # asked again
    assert gate.check("bash", {"command": "env ls"}).allowed  # "always" on a wrapper: this once only
    assert "env" not in lists.extra
    assert not lists.remember("sudo") and not lists.remember("bash")
    assert not any(lists.remember(h) for h in ("make", "awk", "sed", "rm", "curl", "git", "docker", "crontab", "sort"))
    assert gate.check("bash", {"command": "env ls"}).allowed and len(asker.asked) == 4


def test_failed_lists_make_everything_ask_and_keep_the_core_deny(tmp_path, monkeypatch):
    def broken(name):
        raise OSError("gone")
    monkeypatch.setattr(cmd_lists, "_read", broken)
    lists = cmd_lists.shipped()
    assert lists.degraded
    ls = bash_verdict("ls", "bash", lists, str(tmp_path))
    assert ls.decision == "ask" and "could not be read" in ls.reason
    assert bash_verdict("reboot", "bash", lists, str(tmp_path)).decision == "deny"
    assert bash_verdict("sudo ls", "bash", lists, str(tmp_path)).decision == "deny"


def test_env_argument_makes_a_listed_command_ask_sticky(tmp_path):
    manager = SecurityManager(PermissionRules(workspace=str(tmp_path)), bash_asks=True, skip=True, shell="bash", lists=True)
    verdict = manager.check(action_for("bash", {"command": "echo hi", "env": {"LD_PRELOAD": "x.so"}}, str(tmp_path)))
    assert verdict.decision.name == "ASK" and verdict.source == "list" and "environment" in verdict.reason
