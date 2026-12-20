# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 2: one git read-op list (owned by the git tool) and a typed git subject (no commit message)."""

import pytest

from ai_runtime_rex.core.permissions import rules as rules_module
from ai_runtime_rex.core.permissions.actions import GitSubject, action_for
from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules, classify
from ai_runtime_rex.core.tools.git import READ_OPS, _PARAMETERS


def _rules(cfg=None):
    return PermissionRules(cfg or {}, "/ws", persist=False)


def test_read_op_list_is_the_git_tools_and_the_rules_have_no_copy():
    assert not hasattr(rules_module, "_READ_GIT_OPS")
    for op in _PARAMETERS["properties"]["operation"]["enum"]:
        assert (classify("git", {"operation": op}) == "read") == (op in READ_OPS), op


def test_show_is_not_a_tool_operation_and_not_a_read():
    assert "show" not in READ_OPS and "show" not in _PARAMETERS["properties"]["operation"]["enum"]


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_branch_is_allowed_without_asking(mode):
    assert _rules().evaluate("git", {"operation": "branch"}, mode).decision == R.ALLOW


@pytest.mark.parametrize("op", ["status", "diff", "log"])
def test_other_reads_unchanged(op):
    assert _rules().evaluate("git", {"operation": op}, "local").decision == R.ALLOW


@pytest.mark.parametrize("op,extra", [("add", {"files": ["a"]}), ("commit", {"message": "m"}),
                                      ("checkout", {"branch": "dev"})])
def test_writes_still_ask(op, extra):
    assert _rules().evaluate("git", {"operation": op, **extra}, "local").decision == R.ASK


@pytest.mark.parametrize("message", ["push the button", "push", "fix: push origin main", "git push"])
def test_deny_push_does_not_match_a_commit_message_containing_push(message):
    r = _rules({"deny": ["git(push*)", "git(*push*)"], "allow": ["git(commit)"]})
    verdict = r.evaluate("git", {"operation": "commit", "message": message}, "local")
    assert verdict.decision == R.ALLOW


def test_deny_still_matches_the_operation_and_the_branch():
    r = _rules({"deny": ["git(checkout main)", "git(push*)"]})
    assert r.evaluate("git", {"operation": "checkout", "branch": "main"}, "local").decision == R.DENY
    assert r.evaluate("git", {"operation": "checkout", "branch": "dev"}, "local").decision == R.ASK
    assert r.evaluate("git", {"operation": "push"}, "local").decision == R.DENY


def test_the_typed_subject_carries_op_branch_files_and_no_message():
    action = action_for("git", {"operation": "add", "files": ["a.py", "b.py"], "message": "push"}, "/ws")
    assert action.subject == GitSubject("add", "", ("a.py", "b.py"))
    assert action.subject.value == "add" and action.name == "vcs.commit"
    assert action_for("git", {"operation": "checkout", "branch": "dev"}).name == "vcs.branch"


def test_allow_always_for_a_commit_allows_the_operation_not_one_message():
    r = _rules()
    assert r.add_allow_always("git", {"operation": "commit", "message": "first"}) == ["git(commit)"]
    assert r.evaluate("git", {"operation": "commit", "message": "second"}, "local").decision == R.ALLOW
