# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov
# AI models: claude-sonnet-5-5
"""A ``bash(git push*)`` deny rule must also see ``--no-advice`` and a command-line alias (review LOW)."""

import pytest

from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.git_opts import strip_git_options
from ai_runtime_rex.core.permissions.rules import PermissionRules


@pytest.mark.parametrize("cmd", [
    "git --no-advice push", "git --no-advice push origin main", "git -c alias.x=push x",
    "git -c alias.x=push x origin", "git -c advice.a=false -c alias.p=push p", "git -c alias.x='!git push' x",
])
def test_push_is_denied(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", ["git --no-advice status", "git -c alias.x=status x", "git -c user.name=a log"])
def test_other_git_commands_are_not_denied(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision != R.DENY


def test_shell_alias_resolves_to_its_command():
    assert strip_git_options(["git", "-c", "alias.x=!rm -rf /", "x"]) == ["rm", "-rf", "/"]
