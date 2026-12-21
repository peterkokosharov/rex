# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7b: every error or malformed argument in the permission path is a deny, never an allow."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.rt.parts import rex_gate, rex_policy
from rex_tools.permissions import actions
from rex_tools.permissions.actions import SecurityManager, action_for
from rex_tools.permissions.arg_check import arg_problem
from rex_tools.permissions.base import PermissionResult
from rex_tools.permissions.rules import PermissionRules

MODES = [False, True]


@pytest.fixture
def make(tmp_path):
    def build(skip: bool):
        return rex_gate(tmp_path, skip=skip)
    return build


class Boom(Exception):
    pass


@pytest.mark.parametrize("skip", MODES)
@pytest.mark.parametrize("target", ["rex_tools.permissions.actions.git_env_vectors",
                                    "rex_tools.permissions.actions.analyse",
                                    "rex_tools.permissions.rules.PermissionRules.evaluate"])
def test_raising_check_is_a_deny(make, monkeypatch, skip, target):
    gate = make(skip)

    def raiser(*a, **k):
        raise RecursionError("boom")

    mod, _, attr = target.rpartition(".")
    if mod.endswith("PermissionRules"):
        monkeypatch.setattr(PermissionRules, attr, raiser)
    else:
        monkeypatch.setattr(actions, attr, raiser)
    d = gate.check("bash", {"command": "echo hi"}, None)
    assert not d.allowed and "internal check error" in d.reason


@pytest.mark.parametrize("skip", MODES)
def test_raising_hook_is_a_deny(make, skip):
    gate = make(skip)

    class Hooks:
        pre_tool: list = []
        mode = ""
        auto_allowed = False

        def run_pre(self, *a, **k):
            raise MemoryError("boom")

    gate.hooks = Hooks()
    d = gate.check("fileops", {"operation": "list"}, None)
    assert not d.allowed and "internal check error" in d.reason


def test_raising_redirect_check_refuses(make, monkeypatch):
    gate = make(False)
    monkeypatch.setattr(gate.rules, "evaluate", lambda *a, **k: (_ for _ in ()).throw(Boom("x")))
    assert "refused" in gate.check_redirect("http://a.example/", "http://b.example/")


def test_policy_decide_denies_on_error():
    gate = SimpleNamespace(check=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x")),
                           check_redirect=lambda *a: None)
    policy = rex_policy(None, gate=gate)
    call = SimpleNamespace(function={"name": "bash"})
    assert policy.decide(call, {"command": "ls"})[0] == "deny"
    assert policy.decide(SimpleNamespace(function=None), {})[0] == "deny"  # even a malformed call


def test_security_manager_denies_on_error(tmp_path, monkeypatch):
    rules = PermissionRules({}, str(tmp_path))
    monkeypatch.setattr(SecurityManager, "_scan", lambda *a, **k: (_ for _ in ()).throw(Boom("x")))
    v = SecurityManager(rules).check(action_for("bash", {"command": "ls"}, str(tmp_path)), "local")
    assert v.decision == PermissionResult.DENY and v.source == "error"


BAD = [
    ("bash", ["rm", "-rf", "/"]), ("bash", None), ("bash", 123), ("bash", {"command": ["rm"]}),
    ("bash", {"command": None}), ("bash", {"command": 5}), ("bash", {"command": "echo \ud800"}),
    ("bash", {"command": "a\x00b"}), ("fileops", {"operation": "read", "path": {"x": 1}}),
    ("fileops", {"operation": "read", "path": "a\x00b"}), ("webfetch", {"url": ["http://x"]}),
    ("git", {"operation": "add", "files": "a\x00b"}), ("git", {"operation": "add", "files": [1]}),
    ("git", {"operation": "add", "files": 7}), ("edit", {"path": 7, "old_string": "a", "new_string": "b"}),
    ("bash", {"command": "ls", "env": {"A": "\ud800"}}), ("bash", {"command": "ls", "x": ["\ud800"]}),
]


@pytest.mark.parametrize("skip", MODES)
@pytest.mark.parametrize("tool,args", BAD)
def test_malformed_arguments_are_denied(make, skip, tool, args):
    if args is None and tool == "bash":
        args = {"command": None}
    d = make(skip).check(tool, args, None)
    assert not d.allowed and d.source in ("args", "error")


@pytest.mark.parametrize("skip", MODES)
def test_args_list_and_bad_tool_name(make, skip):
    gate = make(skip)
    assert not gate.check("bash", [], None).allowed
    assert not gate.check(None, {"command": "ls"}, None).allowed
    assert not gate.check("ba\ud800sh", {}, None).allowed


def test_lone_surrogate_in_skip_mode_does_not_crash(make):
    d = make(True).check("bash", {"command": "echo \ud800"}, None)
    assert not d.allowed and "invalid argument" in d.reason


def test_valid_arguments_pass_the_check():
    assert arg_problem("bash", {"command": "ls", "cwd": None}) is None
    assert arg_problem("git", {"operation": "add", "files": ["a", "b"]}) is None
    assert arg_problem("edit", {"path": "a", "old_string": "x\x00", "new_string": "y\x00"}) is None
    assert arg_problem("mcp__x__y", {"n": 1, "ok": True, "l": [1, 2]}) is None
    assert arg_problem("bash", None) is None
