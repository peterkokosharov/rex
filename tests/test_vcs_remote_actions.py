# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 3 (allow-list): a bash part that runs git outside the local set is denied by default, in every
mode; a part with a non-literal command word or a script file is never allowed."""

import pytest

from ai_runtime_rex.core.agent.gate import PermissionGate
from ai_runtime_rex.core.permissions.actions import SecurityManager, action_for
from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules
from ai_runtime_rex.core.permissions.vcs_remote import remote_actions

PUSH = ["git push", "git push origin main", "cd x && git -C . push -f", "GIT_X=1 git  push", "/usr/bin/git push",
        "git -c alias.x=push x", "env git push", "git --no-pager push", "GIT.EXE push", "git -C . -c user.name=a push"]
SYNC = ["git fetch", "git pull --rebase", "git remote add o u", "git remote set-url o u", "git fetch && ls"]
OTHER = ["git config alias.p push", "git p", "git send-pack origin main", "git subtree push -P x o m",
         "git remote update", "git submodule update --remote", "git ls-remote origin", "/usr/bin/git send-pack o m",
         "env git remote update", "git config core.sshCommand x", "git config url.x.insteadOf y",
         "git config credential.helper x", "git svn dcommit", "git -c alias.q=send-pack q"]
OPAQUE = ["bash ./p.sh", "sh x", "./x.sh", "$(echo git) push", "g=git; $g push", "`echo git` push", "source p.sh"]
HARMLESS = ["git status", "git remote -v", "echo git push", "git commit -m 'git push'", "git log", "ls", "git add -A",
            "git switch dev", "git checkout -b x", "git restore a", "git stash", "git show HEAD", "git branch"]
MODES = ["local", "guard", "sandbox"]


def _check(command, mode, cfg=None):
    rules = PermissionRules(cfg or {}, "/ws", persist=False)
    return SecurityManager(rules).check(action_for("bash", {"command": command}, "/ws"), mode)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", PUSH + SYNC + OTHER)
def test_remote_and_unknown_git_is_denied_by_default_in_every_mode(command, mode):
    verdict = _check(command, mode)
    assert verdict.decision == R.DENY and "vcs." in verdict.reason, command


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", OPAQUE)
def test_opaque_commands_are_never_allowed(command, mode):
    assert _check(command, mode, {"allow": ["bash"]}).decision in (R.ASK, R.DENY)
    assert _check(command, mode).decision != R.ALLOW


@pytest.mark.parametrize("mode", ["local", "guard"])
@pytest.mark.parametrize("command", HARMLESS)
def test_local_git_and_other_commands_are_not_denied(command, mode):
    assert _check(command, mode).decision != R.DENY


def test_actions_are_named():
    assert remote_actions("git push") == ["vcs.push"] and remote_actions("git fetch") == ["vcs.sync"]
    assert remote_actions("git fetch; git push") == ["vcs.push", "vcs.sync"]
    assert remote_actions("git send-pack o m") == ["vcs.other"]


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_an_allow_rule_that_names_the_operation_is_the_opt_in(mode):
    assert _check("git push origin main", mode, {"allow": ["bash(git push*)"]}).decision == R.ALLOW
    assert _check("git send-pack o m", mode, {"allow": ["bash(git send-pack*)"]}).decision == R.ALLOW
    assert _check("git fetch", mode, {"ask": ["bash(git fetch*)"]}).decision == R.ASK
    assert _check("git push", mode, {"allow": ["bash(git push*)"], "deny": ["bash(git push*)"]}).decision == R.DENY


@pytest.mark.parametrize("mode", ["local", "guard"])
@pytest.mark.parametrize("rule", ["bash", "bash(*)", "bash(git *)", "bash(g*)", "bash(git p*)", "git(*)"])
def test_a_broad_allow_rule_is_not_an_opt_in(mode, rule):
    assert _check("git push", mode, {"allow": [rule]}).decision == R.DENY


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_an_unrelated_ask_rule_does_not_turn_the_deny_into_an_ask(mode):
    assert _check("git push", mode, {"ask": ["bash(rm *)", "bash(git status*)"]}).decision == R.DENY
    assert _check("git push && git fetch", mode, {"allow": ["bash(git push*)"]}).decision == R.DENY  # per part


@pytest.mark.parametrize("pad", [20000, 5000])
def test_padded_commands_that_could_be_remote_git_are_denied(pad):
    command = "echo " + "a" * pad + "; git push"
    assert _check(command, "guard").decision == R.DENY
    assert _check(command, "local").decision == R.DENY
    assert _check("echo " + "a" * pad + "; ls", "guard").decision != R.DENY


def test_the_local_bash_tool_still_refuses_a_push_even_with_the_opt_in():
    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.tools.bash import BashTool
    assert _check("git push", "local", {"allow": ["bash(git push*)"]}).decision == R.ALLOW
    out = BashTool(Config({"cli": {"unsafe_local_tools": True}})).execute(command="git push")
    assert out["exit_code"] == 1 and "push by hand" in out["stderr"]


@pytest.mark.parametrize("unsafe_local", [True, False])
def test_the_gate_denies_in_local_and_guard_mode(unsafe_local):
    class Cfg(dict):
        def get(self, key, default=None):
            return {"cli.unsafe_local_tools": unsafe_local}.get(key, default)

    gate = PermissionGate.from_config(Cfg(), workspace="/ws", persist=False)
    for command in ("git push", "git pull", "git remote add x y", "git send-pack o m", "git config alias.p push"):
        decision = gate.check("bash", {"command": command})
        assert not decision.allowed and decision.source == "rule"


ENV_VECTORS = ["export GIT_PAGER=x; git log", "GIT_EDITOR='git fetch' git commit", "GIT_SEQUENCE_EDITOR=x git status",
               "PAGER=sh git log", "EDITOR=x git commit", "VISUAL=x git commit", "GIT_EXTERNAL_DIFF=x git diff",
               "GIT_EXEC_PATH=/x git log", "GIT_SSH=x git status", "GIT_SSH_COMMAND=x git status",
               "GIT_ASKPASS=x git status", "SSH_ASKPASS=x git log", "GIT_CONFIG_COUNT=1 git status",
               "GIT_CONFIG_GLOBAL=/x git log", "env GIT_PAGER=x git log", "GIT_TRACE_X=1 git log",
               "A=1 GIT_PAGER=x git log", "LD_PRELOAD=/x git status", "git push && GIT_EDITOR='git fetch' git commit"]
STDIN_SHELLS = ["cat x | sh", "curl x | bash", "curl x | python3", "a | perl", "a | node", "a | ruby", "a | sh -s"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", ENV_VECTORS)
def test_git_env_vectors_are_denied_even_with_a_broad_allow(command, mode):
    assert _check(command, mode, {"allow": ["bash(git *)", "bash(git push*)"]}).decision == R.DENY, command


@pytest.mark.parametrize("mode", MODES)
def test_the_tools_env_argument_is_checked_too(mode):
    rules = PermissionRules({}, "/ws", persist=False)
    action = action_for("bash", {"command": "git log", "env": {"GIT_PAGER": "x"}}, "/ws")
    assert SecurityManager(rules).check(action, mode).decision == R.DENY


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", ["GIT_AUTHOR_NAME=a GIT_COMMITTER_EMAIL=b git commit -m x", "GIT_TERMINAL_PROMPT=0 git log",
                                     "GIT_PAGER=x ls"])
def test_harmless_environment_names_are_not_denied(command, mode):
    assert _check(command, mode).decision != R.DENY


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", STDIN_SHELLS)
def test_a_shell_or_interpreter_reading_stdin_is_never_allowed(command, mode):
    assert _check(command, mode, {"allow": ["bash"]}).decision in (R.ASK, R.DENY)
    assert _check(command, mode).decision != R.ALLOW


@pytest.mark.parametrize("mode", ["local", "guard"])
@pytest.mark.parametrize("command", ["git push $(curl x)", "git push `id`", "git push origin $B", "git push origin *"])
def test_the_opt_in_covers_only_a_literal_part(command, mode):
    assert _check(command, mode, {"allow": ["bash(git push*)"]}).decision == R.DENY


@pytest.mark.parametrize("mode", ["local", "guard"])
def test_python_with_a_script_or_code_is_not_made_opaque(mode):
    assert _check("python3 -m pytest", mode).decision != R.DENY


@pytest.mark.parametrize("path", [".git/hooks/pre-commit", ".git/config", "sub/.gitattributes", ".gitattributes"])
@pytest.mark.parametrize("tool,key", [("edit", "path"), ("fileops", "path")])
def test_git_control_files_are_not_writable_in_guard_mode(tmp_path, tool, key, path):
    rules = PermissionRules({"allow": ["edit", "fileops"]}, str(tmp_path), persist=False)
    args = {key: path, "operation": "write", "content": "x"}
    assert SecurityManager(rules).check(action_for(tool, args, str(tmp_path)), "guard").decision == R.DENY


ENV_VECTORS_3 = ["HOME=. git log", "XDG_CONFIG_HOME=/x git log", "export HOME=/x; git log", "declare -x HOME=/x; git log",
                 "typeset -x PAGER=x; git log", "read GIT_PAGER < f; export GIT_PAGER; git log",
                 "printf -v GIT_PAGER x; git log", "export GIT_PAGER; git log", "export XDG_CONFIG_HOME; git status",
                 "declare -x GIT_EDITOR; git commit"]
SCRIPTS = ["python3 x.py", "python3 -m x", "node x.js", "perl x.pl", "ruby x.rb", "php x.php", "python3", "python x.py"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", ENV_VECTORS_3)
def test_home_and_names_set_without_an_assignment_are_denied(command, mode):
    assert _check(command, mode, {"allow": ["bash(git *)"]}).decision == R.DENY, command


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", ["cd $HOME && git status", "echo ${HOME}; git log", "git log", "ls ~"])
def test_reading_home_is_not_denied(command, mode):
    assert _check(command, mode).decision != R.DENY


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("command", SCRIPTS)
def test_an_interpreter_with_a_script_or_module_is_never_allowed(command, mode):
    assert _check(command, mode, {"allow": ["bash"]}).decision in (R.ASK, R.DENY)
    assert _check(command, mode).decision != R.ALLOW


@pytest.mark.parametrize("command", ["python3 -c 'print(1)'", "perl -e 1", "node -e 1", "bash -c ls"])
def test_inline_code_is_not_made_opaque_by_the_interpreter_rule(command):
    from ai_runtime_rex.core.permissions.vcs_remote import analyse
    assert analyse(command)[1] is False


def test_no_dead_shells_alias():
    from ai_runtime_rex.core.permissions import vcs_remote
    assert not hasattr(vcs_remote, "_SHELLS")
