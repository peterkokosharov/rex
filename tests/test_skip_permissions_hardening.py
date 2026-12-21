# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""--dangerously-skip-permissions hardening: secret folders, opaque bash, env leak, no-Docker fallback, hook ask."""

import subprocess
import sys
from types import SimpleNamespace

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ONCE, PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.hooks import commands as hook_commands
from ai_runtime_rex.core.permissions import secret_paths, skip
from rexlib.proc import SKIP_ENV, drop_skip_env
from ai_runtime_rex.core.tools.bash_util import scrubbed_env
from runtime.setup import UsageError, apply_tool_mode


class Asker:
    def __init__(self):
        self.asked = []

    def ask(self, request):
        self.asked.append(request)
        return ALLOW_ONCE


def _gate(tmp_path, on=True, permissions=None):
    data = {"cli": {"unsafe_local_tools": True, "skip_permissions": on},
            "permissions": {"audit_file": str(tmp_path / "audit.jsonl"), **(permissions or {})}}
    asker = Asker()
    return PermissionGate.from_config(Config(data), asker=asker, workspace=str(tmp_path), persist=False), asker


SECRET_BASH = ["cat ~/.ssh/id_rsa", "cp -r ~/.claude x", "ls $HOME/.aws", "type %USERPROFILE%\\.ssh\\id_rsa",
               "ls /home/bob/.ssh", "cd .gnupg && ls", "cat .ssh/config", "echo hi; cat \"$HOME/.ssh/x\"",
               "tar cf x.tar C:\\Users\\a\\.claude"]


@pytest.mark.parametrize("command", SECRET_BASH)
def test_secret_folder_bash_denied_in_skip_mode(tmp_path, command):
    gate, asker = _gate(tmp_path)
    decision = gate.check("bash", {"command": command})
    assert not decision.allowed and "secret folder" in decision.reason
    assert asker.asked == [] and not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize("tool,args", [("edit", {"path": ".ssh/config", "old": "a", "new": "b"}),
                                       ("fileops", {"op": "read", "path": "~/.aws/config"}),
                                       ("fileops", {"op": "write", "path": "sub/.gnupg/x", "content": "x"}),
                                       ("fileops", {"op": "copy", "src": "a", "dest": ".claude/x"})])
def test_secret_folder_files_denied_in_skip_mode(tmp_path, tool, args):
    gate, _ = _gate(tmp_path)
    assert not gate.check(tool, args).allowed


@pytest.mark.parametrize("command", ["ls .sshx", "cat .claude.json", "cat foo.ssh", "ls .claudeignore", "echo ok"])
def test_similar_names_are_not_secret(command):
    assert not secret_paths.names_secret(command)


def test_secret_folder_is_not_denied_without_the_flag(tmp_path):
    gate, asker = _gate(tmp_path, on=False)
    assert gate.check("bash", {"command": "cat ~/.ssh/id_rsa"}).allowed  # asked, the asker said yes
    assert len(asker.asked) == 1


@pytest.mark.parametrize("command", ["sh x.sh", "bash x.sh", "./x.sh", "$(echo ls)", "`echo ls`",
                                     "c=ls; $c -l", "eval ls"])
def test_opaque_bash_denied_in_skip_mode(tmp_path, command):
    gate, _ = _gate(tmp_path)
    decision = gate.check("bash", {"command": command})
    assert not decision.allowed and not decision.auto_allowed, command
    assert "rerun without --dangerously-skip-permissions" in decision.reason or "refused" in decision.reason


def test_opaque_bash_still_asks_without_the_flag(tmp_path):
    gate, asker = _gate(tmp_path, on=False)
    assert gate.check("bash", {"command": "sh x.sh"}).allowed
    assert len(asker.asked) == 1


def test_plain_bash_still_allowed_in_skip_mode(tmp_path):
    gate, asker = _gate(tmp_path)
    assert gate.check("bash", {"command": "ls -la && echo done"}).allowed  # on the allowed list: no question
    assert asker.asked == []


def test_env_leak_is_scrubbed(monkeypatch):
    base = {"PATH": "/bin", SKIP_ENV: "true", "ai_rex_cli__skip_permissions": "1"}
    assert drop_skip_env(base) == {"PATH": "/bin"}
    assert SKIP_ENV not in scrubbed_env(base)
    monkeypatch.setenv(SKIP_ENV, "true")
    assert SKIP_ENV not in scrubbed_env()


def test_hook_child_env_has_no_skip_variable(monkeypatch):
    seen = {}

    def fake_popen(argv, **kwargs):
        seen.update(kwargs)
        raise OSError("stop")

    monkeypatch.setenv(SKIP_ENV, "true")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    hook = hook_commands.parse_hooks([{"command": [sys.executable, "-c", "pass"]}])[0]
    hook_commands.CommandHookRunner([], [])._execute(hook, {})
    assert "env" in seen and SKIP_ENV not in seen["env"]


def test_mcp_child_env_has_no_skip_variable(monkeypatch):
    import rex_mcp as mcp
    seen = {}

    def fake_popen(argv, **kwargs):
        seen.update(kwargs)
        raise OSError("stop")

    monkeypatch.setenv(SKIP_ENV, "true")
    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    with pytest.raises(OSError):
        mcp.StdioTransport([sys.executable, "-c", "pass"], env={SKIP_ENV: "true"})
    assert SKIP_ENV not in seen["env"]


def test_rt_passes_skip_through_the_gate_not_the_environment(monkeypatch):
    from ai_runtime_rex.rt import parts
    monkeypatch.delenv(SKIP_ENV, raising=False)
    gate = parts.rex_gate(config=Config({}), skip=True)
    assert gate.skip_asks
    import os
    assert SKIP_ENV not in os.environ
    assert not parts.rex_gate(config=Config({})).skip_asks


def test_docker_less_fallback_never_enables_skip():
    cfg = Config({"cli": {"skip_permissions": True}})
    note = apply_tool_mode(cfg, flag=False, env_only=True, docker=False)
    assert note and "Docker not found" in note
    with pytest.raises(UsageError, match="fallback"):
        skip.apply(cfg, SimpleNamespace(skip_permissions=False, unsafe_local_tools=False), UsageError, fallback=bool(note))


def test_explicit_env_local_tools_enables_skip():
    cfg = Config({"cli": {"skip_permissions": True, "unsafe_local_tools": True}})
    note = apply_tool_mode(cfg, flag=False, env_only=True, docker=False)
    assert note is None
    skip.apply(cfg, SimpleNamespace(skip_permissions=False, unsafe_local_tools=False), UsageError, fallback=bool(note))
    assert skip.requested(cfg)


def test_hook_ask_counts_as_deny_in_skip_mode(tmp_path):
    gate, asker = _gate(tmp_path)
    gate.hooks = SimpleNamespace(mode="", auto_allowed=False,
                                 run_pre=lambda name, args, caller=None: SimpleNamespace(decision="ask", denied=False, reason=""))
    decision = gate.check("bash", {"command": "ls"})
    assert not decision.allowed and decision.source == "hook" and asker.asked == []


def test_ask_rule_runs_silently_in_skip_mode(tmp_path):
    gate, asker = _gate(tmp_path, permissions={"ask": ["bash(git status*)"]})
    assert gate.check("bash", {"command": "git status"}).auto_allowed and asker.asked == []


def test_audit_file_is_owner_only_on_posix(tmp_path):
    import os
    import stat
    cfg = Config({"permissions": {"audit_file": str(tmp_path / "sub" / "a.jsonl")}})
    skip.log_auto_allowed(cfg, "bash", "ls")
    mode = stat.S_IMODE((tmp_path / "sub" / "a.jsonl").stat().st_mode)
    if os.name == "posix":
        assert mode == 0o600


@pytest.mark.parametrize("command", ["docker run -v ~/.ssh:/r img", "ls ~/.ssh*", "cat .aws:x", "ls .gnupg?"])
def test_secret_name_followed_by_colon_or_star(tmp_path, command):
    assert secret_paths.names_secret(command)
    gate, _ = _gate(tmp_path)
    assert not gate.check("bash", {"command": command}).allowed


def _home_like(tmp_path):
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_rsa").write_text("TOPSECRETKEY", encoding="utf-8")
    (tmp_path / ".ssh" / "notes.txt").write_text("TOPSECRETKEY notes", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.txt").write_text("TOPSECRETKEY too", encoding="utf-8")
    (tmp_path / "src" / ".aws").mkdir()
    (tmp_path / "src" / ".aws" / "c").write_text("TOPSECRETKEY", encoding="utf-8")


def _tool(tmp_path, on):
    import os
    from ai_runtime_rex.core.tools.fileops import FileOpsTool
    os.chdir(tmp_path)
    return FileOpsTool(Config({"cli": {"unsafe_local_tools": True, "skip_permissions": on}}))


@pytest.mark.parametrize("on", [True, False])
def test_fileops_walks_skip_secret_folders_only_in_skip_mode(tmp_path, monkeypatch, on):
    monkeypatch.chdir(tmp_path)
    _home_like(tmp_path)
    tool = _tool(tmp_path, on)
    grep = tool._exec_local("grep", pattern="TOPSECRETKEY", path=".")
    paths = {m["path"].replace("\\", "/") for m in grep["matches"]}
    listing = {f.replace("\\", "/") for f in tool._exec_local("list", path=".", recursive=True)["files"]}
    glob = {f.replace("\\", "/") for f in tool._exec_local("glob", pattern="**/*")["matches"]}
    assert ("src/a.txt" in paths) and ((".ssh/notes.txt" in paths) is not on) and (("src/.aws/c" in paths) is not on)
    assert ".ssh/id_rsa" not in paths  # step 7k: a secret file is never searched, in either mode
    assert (".ssh/id_rsa" in listing) is not on and (".ssh/id_rsa" in glob) is not on


def test_pattern_and_include_naming_secret_are_denied(tmp_path):
    gate, _ = _gate(tmp_path)
    assert not gate.check("fileops", {"op": "glob", "pattern": "**/.ssh/*"}).allowed
    assert not gate.check("fileops", {"op": "grep", "pattern": "x", "include": ".aws/**"}).allowed


def test_acp_child_env_has_no_skip_variable():
    import inspect
    from ai_runtime_rex.core.acp import server
    assert "drop_skip_env(os.environ)" in inspect.getsource(server.ACPServer._spawn)


def test_audit_file_mode_is_tightened_on_posix(tmp_path):
    import os
    import stat
    path = tmp_path / "a.jsonl"
    path.write_text("", encoding="utf-8")
    path.chmod(0o666)
    skip.log_auto_allowed(Config({"permissions": {"audit_file": str(path)}}), "bash", "ls")
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
