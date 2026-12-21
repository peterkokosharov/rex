# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""--dangerously-skip-permissions: every ask is allowed, every deny stays, loud and audited."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ONCE, PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.hooks.commands import CommandHookRunner
from ai_runtime_rex.core.permissions import skip
from ai_runtime_rex.web import config as webconfig
from ai_runtime_rex.web import rexproc
from runtime.setup import UsageError


class Asker:
    def __init__(self):
        self.asked = []

    def ask(self, request):
        self.asked.append(request)
        return ALLOW_ONCE


def _gate(tmp_path, on=True, local=True, permissions=None):
    data = {"cli": {"unsafe_local_tools": local, "skip_permissions": on},
            "permissions": {"audit_file": str(tmp_path / "audit.jsonl"), **(permissions or {})}}
    asker = Asker()
    return PermissionGate.from_config(Config(data), asker=asker, workspace=str(tmp_path), persist=False), asker


def _audit(tmp_path):
    path = tmp_path / "audit.jsonl"
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@pytest.mark.parametrize("tool,args", [("fileops", {"op": "write", "path": "a.txt", "content": "x"})])
def test_ask_becomes_allow(tmp_path, tool, args):
    gate, asker = _gate(tmp_path)
    decision = gate.check(tool, args)
    assert decision.allowed and decision.auto_allowed and decision.source == "skip"
    assert asker.asked == []


def test_without_the_flag_it_still_asks(tmp_path):
    gate, asker = _gate(tmp_path, on=False)
    assert gate.check("bash", {"command": "make"}).allowed
    assert len(asker.asked) == 1


def test_deny_rule_still_denies(tmp_path):
    gate, asker = _gate(tmp_path, permissions={"deny": ["bash(rm *)", "edit(**/.env)"]})
    assert not gate.check("bash", {"command": "rm -rf x"}).allowed
    assert not gate.check("edit", {"path": "sub/.env", "old": "a", "new": "b"}).allowed
    assert _audit(tmp_path) == []


@pytest.mark.parametrize("command", ["git push origin main", "git -c core.sshCommand=x status", "git fetch",
                                     "git pull"])
def test_builtin_refusals_stay(tmp_path, command):
    gate, _ = _gate(tmp_path)
    decision = gate.check("bash", {"command": command})
    assert not decision.allowed and not decision.auto_allowed


def test_git_internal_write_stays_denied(tmp_path):
    gate, _ = _gate(tmp_path)
    assert not gate.check("fileops", {"op": "write", "path": ".git/hooks/pre-commit", "content": "x"}).allowed


def test_guard_mode_is_not_affected(tmp_path):
    gate, _ = _gate(tmp_path, local=False)
    assert not gate.skip_asks
    assert not gate.check("bash", {"command": "ls"}).auto_allowed


def test_audit_line_is_masked_and_clipped(tmp_path):
    gate, _ = _gate(tmp_path, permissions={"ask": ["bash(echo *)"]})  # a user ask rule: skip answers it, the lists do not
    gate.check("bash", {"command": "echo 'Authorization: Bearer sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123' "
                                   + "x" * 400})
    (line,) = _audit(tmp_path)
    assert line["action"] == "auto_allowed" and line["details"]["tool"] == "bash"
    assert "abcdefghijklmnop" not in line["details"]["target"]
    assert len(line["details"]["target"]) <= skip.CLIP + 3


def test_bad_value_counts_as_off():
    assert not skip.requested(Config({"cli": {"skip_permissions": "maybe"}}))
    assert not skip.requested(Config({"cli": {"skip_permissions": "off"}}))
    assert skip.requested(Config({"cli": {"skip_permissions": "yes"}}))


def test_hook_payload_carries_auto_allowed():
    runner = CommandHookRunner([], [])
    runner.auto_allowed = True
    assert runner._payload("pre_tool", "bash", {})["auto_allowed"] is True
    assert "auto_allowed" not in runner._payload("post_tool", "bash", {})


def test_flag_without_local_tools_is_refused():
    cfg = Config({})
    with pytest.raises(UsageError, match="only valid together with --local-tools"):
        skip.apply(cfg, SimpleNamespace(skip_permissions=True, unsafe_local_tools=False), UsageError)
    cfg = Config({"cli": {"skip_permissions": True, "unsafe_local_tools": False}})
    with pytest.raises(UsageError):
        skip.apply(cfg, SimpleNamespace(skip_permissions=False, unsafe_local_tools=False), UsageError)


def test_banner_printed_and_flag_wins(capsys, monkeypatch):
    monkeypatch.setattr(skip, "_announced", False)
    cfg = Config({"cli": {"skip_permissions": False, "unsafe_local_tools": True}})
    skip.apply(cfg, SimpleNamespace(skip_permissions=True, unsafe_local_tools=True), UsageError)
    assert skip.BANNER in capsys.readouterr().err
    assert cfg.get(skip.KEY) is True


def test_parser_knows_the_flag():
    from runtime.cli_args import create_parser
    args = create_parser().parse_args(["--local-tools", "--dangerously-skip-permissions", "hi"])
    assert args.skip_permissions and args.unsafe_local_tools


def test_web_ignores_the_cli_setting(tmp_path):
    env = rexproc.child_env({"AI_REX_CLI__SKIP_PERMISSIONS": "true"}, "")
    assert env["AI_REX_CLI__SKIP_PERMISSIONS"] == "false"
    cfg = webconfig.Config(local_tools=True)
    argv, _, _ = rexproc.build_command(cfg, rexproc.Child(workspace=str(tmp_path)), {})
    assert "--dangerously-skip-permissions" not in argv


def test_web_config_key_enables_it(tmp_path):
    cfg = webconfig.Config(local_tools=True, skip_permissions=True)
    argv, _, _ = rexproc.build_command(cfg, rexproc.Child(workspace=str(tmp_path)), {})
    assert "--dangerously-skip-permissions" in argv


def test_web_key_needs_local_tools(tmp_path):
    ini = Path(tmp_path) / "rex-web.config"
    ini.write_text("[web]\nskip_permissions = yes\n", encoding="utf-8")
    with pytest.raises(webconfig.ConfigError, match="needs local_tools"):
        webconfig.load(str(ini), {})
    ini.write_text("[web]\nskip_permissions = yes\nlocal_tools = yes\n", encoding="utf-8")
    assert webconfig.load(str(ini), {}).skip_permissions
    env = {"REX_WEB_LOCAL_TOOLS": "yes", "AI_REX_CLI__SKIP_PERMISSIONS": "true"}
    assert not webconfig.load(None, env).skip_permissions
