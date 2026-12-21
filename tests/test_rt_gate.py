# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 4: ``rex rt`` (the prompt) builds its gate from the user's rules and hooks, like ``rex rt ARGS``,
and checks webfetch redirects."""

import sys

import pytest
from rexlib import ToolCall

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.rt import parts

DENY = {"permissions": {"deny": ["bash(rm *)", "fileops(read:secrets/**)", "webfetch(domain:evil.test)"],
                        }}


def _call(name):
    return ToolCall(id="c", function={"name": name, "arguments": ""})


def _line_mode(tmp_path, data):
    decide = parts.rex_policy(tmp_path, parts.rex_gate(tmp_path, Config(data))).decide
    return lambda name, **args: decide(_call(name), args)[0]


def _args_mode(tmp_path, data):
    """What ``rex rt ARGS`` (the ai-rex engine) builds from the same config."""
    gate = PermissionGate.from_config(Config(data), workspace=str(tmp_path), persist=False)
    return lambda name, **args: "allow" if gate.check(name, args).allowed else "deny"


CALLS = [("bash", {"command": "rm -rf x"}, "deny"), ("fileops", {"operation": "read", "path": "secrets/k"}, "deny"),
         ("webfetch", {"url": "https://evil.test/x"}, "deny")]


@pytest.mark.parametrize("name,args,expected", CALLS)
@pytest.mark.parametrize("mode", [_line_mode, _args_mode], ids=["rt-line-mode", "rt-args-mode"])
def test_a_user_deny_rule_denies_in_both_rt_modes(tmp_path, mode, name, args, expected):
    assert mode(tmp_path, {**DENY, "cli": {"unsafe_local_tools": True}})(name, **args) == expected


def test_line_mode_keeps_the_local_defaults_without_user_rules(tmp_path):
    verdict = _line_mode(tmp_path, {})
    assert verdict("fileops", operation="read", path="a") == "allow"
    assert verdict("fileops", operation="write", path="a", content="x") == "ask"
    assert verdict("bash", command="make") == "ask"  # not on the allowed list
    assert verdict("bash", command="ls") == "allow"  # on it (step 7g)
    assert verdict("webfetch", url="https://example.org") == "ask"


def test_line_mode_denies_push_by_default(tmp_path):
    assert _line_mode(tmp_path, {})("bash", command="git push")[:4] == "deny"


def test_a_user_ask_rule_asks_in_line_mode(tmp_path):
    verdict = _line_mode(tmp_path, {"permissions": {"ask": ["fileops(read:docs/**)"]}})
    assert verdict("fileops", operation="read", path="docs/a") == "ask"


def test_a_pre_tool_hook_blocks_in_line_mode(tmp_path):
    hook = tmp_path / "hook.py"
    hook.write_text("import sys\nsys.stderr.write('no bash today')\nsys.exit(2)\n", encoding="utf-8")
    data = {"hooks": {"pre_tool": [{"match": "bash", "command": [sys.executable, str(hook)]}]}}
    decide = parts.rex_policy(tmp_path, parts.rex_gate(tmp_path, Config(data))).decide
    verdict, reason = decide(_call("bash"), {"command": "ls"})
    assert verdict == "deny" and "no bash today" in reason
    assert decide(_call("fileops"), {"operation": "read", "path": "a"})[0] == "allow"


def test_a_hook_allow_never_allows_bash_without_a_question(tmp_path):
    hook = tmp_path / "ok.py"
    hook.write_text("print('{\"decision\": \"allow\"}')\n", encoding="utf-8")
    data = {"hooks": {"pre_tool": [{"match": "*", "command": [sys.executable, str(hook)]}]}}
    decide = parts.rex_policy(tmp_path, parts.rex_gate(tmp_path, Config(data))).decide
    assert decide(_call("bash"), {"command": "rm -rf ~"})[0] == "ask"  # the question stays; no asker = deny
    assert decide(_call("fileops"), {"operation": "write", "path": "a", "content": "x"})[0] == "allow"  # other tools: a hook may allow
    gate = PermissionGate.from_config(Config(data), workspace=str(tmp_path), persist=False)  # no asker
    assert not gate.check("bash", {"command": "rm -rf ~"}).allowed


def test_the_prompt_treats_bash_as_outward_so_no_always():
    assert "bash" in parts.OUTWARD
    assert "bash" in parts.options().outward


def _webfetch(tools):
    return next(t for t in tools if t.name == "webfetch")


def test_webfetch_redirect_check_is_the_gates(tmp_path):
    gate = parts.rex_gate(tmp_path, Config(DENY))
    check = _webfetch(parts.default_tools(gate)).redirect_check
    assert check is not None
    assert "refused" in check("https://ok.test/a", "https://evil.test/b")  # a redirect to a denied host
    assert "refused" in check("https://ok.test/a", "https://other.test/b")  # another host: needs its own permission
    assert check("https://ok.test/a", "https://ok.test/b") is None  # same host: follow


def test_default_tools_without_a_gate_have_no_redirect_check():
    assert _webfetch(parts.default_tools()).redirect_check is None


def test_the_rt_main_wires_gate_policy_and_redirects(tmp_path, monkeypatch):
    from ai_runtime_rex.rt import __main__ as rt_main
    seen = {}
    monkeypatch.setattr(rt_main.cli, "workflow", lambda cfg, env, tools, options: seen.update(
        tools=tools, options=options) or 0)
    monkeypatch.setattr(rt_main, "banner", lambda cfg: "")
    assert rt_main.main([]) == 0
    assert _webfetch(seen["tools"]).redirect_check is not None and seen["options"].policy.decide is not None


def test_rex_gate_does_not_mutate_the_passed_config(tmp_path):
    config = Config({"permissions": {"deny": ["bash(rm *)"]}})
    parts.rex_gate(tmp_path, config)
    assert config.get("cli.unsafe_local_tools") is None
