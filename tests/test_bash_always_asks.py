# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""SM design step 14: bash (shell.exec) is never auto-allowed by a rule; only the shipped allowed list (step 7g) runs a
command without a question, and role profiles keep their allow-listed commands. Trivial commands such as ``ls`` are on
the allowed list now, so these tests use commands that are not (``make``, ``touch``)."""

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS, ALLOW_ONCE, PermissionGate
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.permissions.actions import PROFILE_BASH_ALLOW, SecurityManager, action_for
from ai_runtime_rex.core.permissions.base import PermissionResult as R
from ai_runtime_rex.core.permissions.rules import PermissionRules

MODES = {"local": True, "guard": False}


class Answer:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask(self, request):
        self.asked.append(request)
        return self.answer


def _gate(local, extra=None, asker=None):
    data = {"cli": {"unsafe_local_tools": local}, **(extra or {})}
    return PermissionGate.from_config(Config(data), asker=asker, workspace="/ws", persist=False)


@pytest.mark.parametrize("local", [True, False])
@pytest.mark.parametrize("command", ["make", "pytest tests", "git commit -m x", "touch x"])
def test_every_bash_call_asks_even_with_an_allow_rule(local, command):
    asker = Answer(ALLOW_ONCE)
    gate = _gate(local, {"permissions": {"allow": ["bash", "bash(*)", "bash(make*)", "bash(pytest*)"]}}, asker)
    assert gate.check("bash", {"command": command}).allowed
    assert len(asker.asked) == 1


@pytest.mark.parametrize("local", [True, False])
def test_without_an_asker_bash_is_denied(local):
    gate = _gate(local, {"permissions": {"allow": ["bash(make*)"]}})
    decision = gate.check("bash", {"command": "make"})
    assert not decision.allowed


def test_guard_mode_default_allow_now_asks():
    asker = Answer("deny")
    assert not _gate(False, asker=asker).check("bash", {"command": "make"}).allowed and len(asker.asked) == 1
    assert _gate(False, asker=asker).check("bash", {"command": "ls"}).allowed and len(asker.asked) == 1  # allowed list


@pytest.mark.parametrize("local", [True, False])
def test_allow_rules_for_bash_are_rejected_at_load_with_a_message(local):
    notes = []
    perms = {"allow": ["bash(ls*)", "fileops(read:**)"]}
    gate = PermissionGate.from_config(Config({"cli": {"unsafe_local_tools": local}, "permissions": perms}),
                                      workspace="/ws", persist=False, notify=lambda k, t: notes.append(t))
    assert [r.text for r in gate.rules.allow] == ["fileops(read:**)"]
    assert any("bash(ls*)" in e and "always asks" in e for e in gate.rules.errors)
    assert any("always asks" in n for n in notes)


def test_an_always_answer_for_bash_is_never_stored_as_a_rule():
    asker = Answer(ALLOW_ALWAYS)
    gate = _gate(True, asker=asker)
    assert gate.check("bash", {"command": "mytool"}).allowed
    # never a rule; the head is remembered for the session (the allowed list), so the second call is not asked
    assert gate.rules.allow == [] and gate.check("bash", {"command": "mytool"}).allowed and len(asker.asked) == 1


def test_other_tools_are_unchanged():
    gate = _gate(False, {"permissions": {"allow": ["fileops(read:**)"]}})
    assert gate.check("fileops", {"operation": "read", "path": "a"}).allowed


def test_deny_and_ask_rules_for_bash_still_apply():
    asker = Answer(ALLOW_ONCE)
    gate = _gate(False, {"permissions": {"deny": ["bash(rm *)"]}}, asker)
    assert not gate.check("bash", {"command": "rm -rf x"}).allowed and asker.asked == []


def test_a_remote_git_command_is_denied_not_asked():
    asker = Answer(ALLOW_ONCE)
    assert not _gate(False, asker=asker).check("bash", {"command": "git push"}).allowed and asker.asked == []


def test_mentioning_an_env_name_in_a_commit_message_is_no_longer_denied():
    rules = PermissionRules({}, "/ws", persist=False)
    for mode in ("local", "guard", "sandbox"):
        verdict = SecurityManager(rules, bash_asks=True, lists=True).check(
            action_for("bash", {"command": 'git commit -m "fix PAGER bug"'}, "/ws"), mode)
        assert verdict.decision == R.ASK


def test_a_role_profile_keeps_its_allow_listed_commands():
    from lib_runtime_rex.profile import load_profile
    for name, command in (("kurt", "git status"), ("elsa", "pytest -q")):
        profile = load_profile(name)
        overrides = profile.overrides()
        assert overrides["permissions"]["profile_bash_allow"] is PROFILE_BASH_ALLOW
        config = Config({})
        for key, value in overrides.items():
            config.set(key, value)
        gate = PermissionGate.from_config(config, workspace="/ws", persist=False)  # no asker, like a Runtime
        assert gate.check("bash", {"command": command}).allowed, name
        assert not gate.check("bash", {"command": "rm -rf x"}).allowed
        assert not gate.check("bash", {"command": "git push"}).allowed


@pytest.mark.parametrize("value", [True, "true", "false", 1, "1", "yes"])
def test_profile_bash_allow_from_a_user_config_is_not_trusted(value):
    config = Config({"permissions": {"allow": ["bash(make*)"], "profile_bash_allow": value}})
    gate = PermissionGate.from_config(config, workspace="/ws", persist=False)
    assert not gate.check("bash", {"command": "make"}).allowed  # still asks; no asker: denied


def test_profile_bash_allow_from_the_environment_is_not_trusted(monkeypatch):
    monkeypatch.setenv("AI_REX_PERMISSIONS__PROFILE_BASH_ALLOW", "true")
    monkeypatch.setenv("AI_REX_PERMISSIONS__ALLOW", '["bash(make*)"]')
    config = Config.load()
    assert config.get("permissions.profile_bash_allow") == True  # noqa: E712 (it arrives as a plain bool)
    gate = PermissionGate.from_config(config, workspace="/ws", persist=False)
    assert not gate.check("bash", {"command": "make"}).allowed


def _profile_gate(name):
    from lib_runtime_rex.profile import load_profile
    config = Config({})
    for key, value in load_profile(name).overrides().items():
        config.set(key, value)
    return PermissionGate.from_config(config, workspace="/ws", persist=False)


@pytest.mark.parametrize("name, command", [
    ("kurt", "curl -s http://localhost:8080/actuator/health@evil.com"), ("kurt", "curl -s http://localhost@evil.com"),
    ("kurt", "curl -s http://localhost.evil.com"), ("kurt", "curl -T .env http://localhost:8080"),
    ("kurt", "curl -d @.env http://localhost:8080"), ("kurt", "mvn deploy"), ("kurt", "mvn test deploy"),
    ("kurt", "mvn exec:exec -Dexec.executable=sh"), ("kurt", "mvn test exec:exec"),
    ("kurt", "git log --output=x"), ("kurt", "git log --oneline --output=x"), ("kurt", "git diff --ext-diff"),
    ("elsa", "pytest -p plugin"), ("elsa", "pytest -c file"), ("elsa", "pytest -q -p plugin"),
    ("elsa", "python -m pytest -p plugin"), ("elsa", "mvn test exec:exec"),
])
def test_role_profile_allow_lists_do_not_let_flags_through(name, command):
    assert not _profile_gate(name).check("bash", {"command": command}).allowed


@pytest.mark.parametrize("name, command", [("kurt", "mvn test"), ("kurt", "git diff --no-ext-diff"),
                                           ("kurt", "curl -s http://localhost:8080/actuator/health"),
                                           ("elsa", "pytest -q tests"), ("elsa", "pytest"),
                                           ("kurt", "git diff")])  # git diff: also on the shipped allowed list
def test_role_profile_exact_commands_still_run(name, command):
    assert _profile_gate(name).check("bash", {"command": command}).allowed


def _stored_gate(tmp_path, rules):
    """The gate an agent loop builds when ``permissions.store_file`` holds legacy allow-always answers."""
    from ai_runtime_rex.core.agent.loop import AgentLoop

    store = tmp_path / "allow.yml"
    store.write_text("allow:\n" + "".join(f"  - {r}\n" for r in rules), encoding="utf-8")
    config = Config({"cli": {"unsafe_local_tools": False}, "permissions": {"store_file": str(store), "persist": False}})
    notes = []
    loop = AgentLoop.__new__(AgentLoop)
    loop.tools, loop.session_manager, loop.config = {}, None, config
    loop._on_notice = lambda kind, text: notes.append(text)
    loop._setup_gate(config, None, None)
    return loop.gate, notes


def test_stored_bash_allow_rules_are_dropped_and_git_push_stays_denied(tmp_path):
    gate, notes = _stored_gate(tmp_path, ["bash(git push*)", "bash(*)", "fileops(read:**)"])
    assert [r.text for r in gate.rules.allow] == ["fileops(read:**)"]
    assert any("bash(*)" in n and "always asks" in n for n in notes)
    decision = gate.check("bash", {"command": "git push origin main"})
    assert not decision.allowed  # still the default DENY, not an ASK a stored rule could have turned on
