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


@pytest.mark.parametrize("cmd", [
    "git -c alias.p=push P", "git -c alias.X=push x", "git -c alias.a=b -c alias.b=push a",
    "git -c alias.A=B -c alias.b=push a",
])
def test_alias_case_and_chain_resolve_to_push(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", [
    "git --config-env=alias.p=X p", "git -c include.path=/tmp/x status", "git -c includeIf.gitdir:/a/.path=/x log",
    "git -c alias.p=p p", "GIT_CONFIG_COUNT=1 git status", "env GIT_CONFIG_PARAMETERS=x git log",
    "GIT_CONFIG_KEY_0=alias.p git status", "echo hi; GIT_CONFIG_VALUE_0=push git status",
    "git -c core.sshCommand=/tmp/x fetch", "git -c core.sshcommand=/tmp/x fetch", "git --config-env core.sshCommand fetch",
    "git --config-env=core.sshCommand=V fetch", "git -c core.fsmonitor=/tmp/x status", "git -c core.hooksPath=/tmp/h commit",
    "export GIT_CONFIG_COUNT; git status", "env -i GIT_CONFIG_GLOBAL=/x git status",
])
def test_config_injection_is_denied_without_any_rule(cmd):
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


def test_config_env_variables_in_the_env_argument_are_denied():
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": "git status", "env": {"GIT_CONFIG_COUNT": "1"}},
                      "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", [
    "grep -r GIT_CONFIG_COUNT src/", "grep -rn 'GIT_CONFIG_KEY_0' .", "cat docs/GIT_CONFIG_PARAMETERS.md",
    "git -c user.name=x status",
])
def test_git_config_names_as_text_are_not_injection(cmd):
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision != R.DENY


def test_write_tools_never_touch_git_internals_in_any_mode(tmp_path):
    (tmp_path / ".git").mkdir()
    r = PermissionRules({"allow": ["edit(**)", "fileops(**)"]}, str(tmp_path), persist=False)
    for mode in ("local", "guard"):
        for tool, args in [
            ("edit", {"path": ".git/hooks/pre-commit"}), ("edit", {"path": "sub/.git"}),
            ("fileops", {"operation": "write", "path": ".git"}), ("edit", {"path": ".Git/config"}),
            ("fileops", {"operation": "write", "path": "x", "dest": ".GIT/config"}),
        ]:
            v = r.evaluate(tool, args, mode)
            assert v.decision == R.DENY and "git control files" in v.reason, (mode, tool, args)
        assert r.evaluate("edit", {"path": "src/a.py"}, mode).decision != R.DENY
        assert r.evaluate("fileops", {"operation": "read", "path": ".git/config"}, mode).decision != R.DENY


def test_gitmodules_and_hooks_folder_are_denied_only_in_guard_mode(tmp_path):
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n\thooksPath = .husky/_\n", encoding="utf-8")
    (tmp_path / ".husky" / "_").mkdir(parents=True)
    r = PermissionRules({"allow": ["edit(**)", "fileops(**)"]}, str(tmp_path), persist=False)
    for tool, args in [("edit", {"path": ".gitmodules"}), ("edit", {"path": "a/.GitModules"}),
                       ("edit", {"path": ".husky/pre-commit"}),
                       ("fileops", {"operation": "write", "path": ".husky/_/h"})]:
        v = r.evaluate(tool, args, "guard")
        assert v.decision == R.DENY and "git control files" in v.reason and "restart" not in v.reason, args
        assert "own shell" in v.reason
        assert r.evaluate(tool, args, "local").decision != R.DENY, args


@pytest.mark.parametrize("cmd", ["GIT_DIR=/x git status", "export GIT_WORK_TREE=/x; git log",
                                 "env GIT_COMMON_DIR=/x git status"])
def test_git_dir_env_assignments_are_denied(cmd):
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


def test_flags_have_no_duplicates():
    from ai_runtime_rex.core.permissions import git_opts
    src = open(git_opts.__file__, encoding="utf-8").read()
    block = src[src.index("_FLAGS = {"):src.index("}", src.index("_FLAGS = {"))]
    names = [w.strip(",") for w in block.split() if w.strip(",").startswith('"--')]
    assert names and len(names) == len(set(names))


@pytest.mark.parametrize("cmd", [
    "git.exe push", "GIT push", "Git.EXE push", "git.exe -C . push", r'"C:\Program Files\Git\cmd\git.exe" push',
    "C:/Git/bin/GIT.exe --no-advice push", "/usr/bin/git push", "env GIT.EXE push", "cmd.exe /c git.exe push",
    "git.exe -c alias.x=push x",
])
def test_git_by_any_name_is_still_git_for_the_push_deny(cmd):
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


@pytest.mark.parametrize("cmd", [
    "git.exe -c core.hooksPath=x status", "GIT -c core.fsmonitor=x status", "git.exe --config-env=alias.p=X p",
    "git --git-dir=/tmp/x status", "git --git-dir /tmp/x status", "git.exe --work-tree=/tmp status",
    "git --work-tree /tmp status", "GIT --git-dir=. log",
])
def test_config_injection_and_redirect_options_are_denied_for_any_git_name(cmd):
    r = PermissionRules({}, "/ws", persist=False)
    assert r.evaluate("bash", {"command": cmd}, "guard").decision == R.DENY


def test_other_programs_named_like_git_are_not_git():
    r = PermissionRules({"deny": ["bash(git push*)"]}, "/ws", persist=False)
    for cmd in ("gitk push", "git-lfs push", "mygit.exe push", "git.exe status"):
        assert r.evaluate("bash", {"command": cmd}, "guard").decision != R.DENY
