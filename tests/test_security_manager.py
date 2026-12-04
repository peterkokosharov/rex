# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 1: ``SecurityManager.check(action)`` gives the verdicts ``PermissionRules.evaluate`` gives."""

import pytest

from ai_runtime_rex.core.permissions.actions import (
    Action, GitSubject, SecurityManager, Subject, action_for)
from ai_runtime_rex.core.permissions.rules import PermissionRules

CFG = {"deny": ["bash(rm *)", "fileops(read:secrets/**)", "webfetch(domain:evil.test)"],
       "ask": ["bash(git commit*)"], "allow": ["bash(pytest *)", "fileops(read:src/**)", "git(status)"]}
CALLS = [
    ("bash", {"command": "pytest tests"}), ("bash", {"command": "rm -rf x"}), ("bash", {"command": "ls; rm y"}),
    ("bash", {"command": "echo $(whoami)"}), ("bash", {"command": "git commit -m x"}),
    ("fileops", {"operation": "read", "path": "src/a.py"}), ("fileops", {"operation": "read", "path": "secrets/k"}),
    ("fileops", {"operation": "grep", "path": "secrets"}), ("fileops", {"operation": "write", "path": "a"}),
    ("edit", {"path": "src/a.py"}), ("git", {"operation": "status"}), ("git", {"operation": "commit", "message": "x"}),
    ("git", {"operation": "log"}), ("git", {"operation": "checkout", "branch": "dev"}),
    ("webfetch", {"url": "https://evil.test/x"}), ("webfetch", {"url": "https://ok.test/x"}),
    ("websearch", {"query": "q"}), ("mcp__srv__tool", {}), ("load_skill", {"name": "x"}), ("unknown_tool", {}),
]


@pytest.mark.parametrize("mode", ["local", "guard", "sandbox"])
@pytest.mark.parametrize("tool,args", CALLS)
def test_facade_verdict_equals_rules_verdict(tool, args, mode):
    rules = PermissionRules(CFG, "/ws", persist=False)
    assert SecurityManager(rules).check(action_for(tool, args, "/ws"), mode) == rules.evaluate(tool, args, mode)


@pytest.mark.parametrize("tool,args,name,kind,subject_type", [
    ("fileops", {"operation": "read", "path": "a"}, "fs.read", "read", "path"),
    ("fileops", {"operation": "grep", "path": "a"}, "fs.search", "read", "path"),
    ("fileops", {"operation": "write", "path": "a"}, "fs.write", "write", "path"),
    ("edit", {"path": "a"}, "fs.edit", "write", "path"),
    ("bash", {"command": "ls"}, "shell.exec", "exec", "cmd"),
    ("webfetch", {"url": "https://a.test"}, "web.fetch", "network", "url"),
    ("git", {"operation": "status"}, "vcs.read", "read", "repo"),
    ("git", {"operation": "commit", "message": "m"}, "vcs.commit", "write", "repo"),
    ("mcp__s__t", {}, "mcp.call", "mcp", "server"),
])
def test_action_is_typed(tool, args, name, kind, subject_type):
    action = action_for(tool, args, "/ws")
    assert (action.name, action.kind, action.subject.type) == (name, kind, subject_type)
    assert isinstance(action, Action) and isinstance(action.subject, (Subject, GitSubject))
