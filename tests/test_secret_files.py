# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Secret files (security step 7k): the name check, ask in normal mode, deny under skip, the answer ``a`` for one exact
file, the allow buffer that never holds a secret, and grep that never reads one."""

from __future__ import annotations

import pytest

from ai_runtime_rex.core.agent.gate import ALLOW_ALWAYS, ALLOW_ALWAYS_FOLDER, ALLOW_ONCE, PermissionGate
from ai_runtime_rex.core.config import Config
from rex_tools.permissions import secret_paths
from rex_tools.permissions.actions import SecurityManager, action_for
from rex_tools.permissions.rules import PermissionRules, buffer_target

SECRET = [".env", ".env.local", ".envrc",  # 7p: .envrc is a secret (direnv exports tokens)
           "sub/.ENV", ".env ", ".env.", ".env::$DATA", ".env:x", ".\u0435nv", ".env\u200b",
          "\uff0eenv", "id_rsa", "id_ed25519", "x/.ssh/config", ".aws/credentials", "credentials.json", ".git/config",
          ".git\\config", ".netrc", "_netrc", ".npmrc", ".pypirc", ".git-credentials", ".docker/config.json",
          ".kube/config", "secrets.yaml", "secrets.yml", "a/server.PEM", "k.jks", "x.kdbx", "login.keychain-db",
          "terraform.tfvars", "prod.tfstate", ".pgpass", ".my.cnf", ".htpasswd", ".password-store/a", "C:\\u\\.ssh\\k"]
NOT_SECRET = [".env.example", ".env.sample", ".env.template", "id_rsa.pub", "README.md", "src/environment.py",
              ".sshx", ".claude.json", "config", "git/config", "keys.txt", "credentials.md", "x.pem.txt"]


@pytest.mark.parametrize("path", SECRET)
def test_secret_names(path):
    assert secret_paths.names_in(path), path


@pytest.mark.parametrize("path", NOT_SECRET)
def test_not_secret_names(path):
    assert not secret_paths.names_in(path), path


def test_bash_text_and_plain_echo():
    assert secret_paths.names_secret("cat server.pem | wc") and secret_paths.names_secret("tar cf x ~/.ssh")
    assert secret_paths.names_secret("type C:\\a\\.env") and not secret_paths.names_secret("ls src docs")
    assert secret_paths.secret_names("bash", {"command": "echo id_rsa"}) == []  # a plain echo reads nothing
    assert secret_paths.secret_names("bash", {"command": "echo id_rsa > x"})
    assert secret_paths.secret_names("bash", {"command": "echo .ssh"})  # a folder name still counts


def test_a_huge_command_is_scanned_in_bounded_time():
    assert secret_paths.names_in("x " * 1_000_000) == []


def _manager(ws, skip=False, allow=()):
    rules = PermissionRules({"allow": list(allow)}, str(ws), persist=False)
    return SecurityManager(rules, bash_asks=True, skip=skip, shell="bash", lists=True)


def _check(manager, tool, args, ws):
    return manager.check(action_for(tool, args, str(ws)))


@pytest.mark.parametrize("args", [{"operation": "read", "path": ".env"}, {"operation": "grep", "pattern": "K", "path": ".env"},
                                  {"operation": "write", "path": ".env", "content": "a"}])
def test_normal_mode_asks_skip_mode_denies(tmp_path, args):
    asked = _check(_manager(tmp_path), "fileops", args, tmp_path)
    assert asked.decision.name == "ASK" and "secret file" in asked.reason
    assert _check(_manager(tmp_path, skip=True), "fileops", args, tmp_path).decision.name == "DENY"


def test_edit_asks_and_list_glob_show_names_only(tmp_path):
    manager = _manager(tmp_path)
    assert _check(manager, "edit", {"path": ".env", "old_string": "a", "new_string": "b"}, tmp_path).decision.name == "ASK"
    assert _check(manager, "fileops", {"operation": "list", "path": "."}, tmp_path).decision.name == "ALLOW"
    assert _check(manager, "fileops", {"operation": "glob", "root": ".", "pattern": "**/.env"}, tmp_path).decision.name == "ALLOW"
    assert _check(manager, "fileops", {"operation": "read", "path": ".env.example"}, tmp_path).decision.name == "ALLOW"


def test_an_explicit_allow_rule_names_the_file(tmp_path):
    read = {"operation": "read", "path": ".env"}
    for skip in (False, True):
        manager = _manager(tmp_path, skip=skip, allow=["fileops(read:.env)"])
        assert _check(manager, "fileops", read, tmp_path).decision.name == "ALLOW"
        assert _check(manager, "fileops", {"operation": "read", "path": "id_rsa"}, tmp_path).decision.name != "ALLOW"
        broad = _manager(tmp_path, skip=skip, allow=["fileops(read:*)", "fileops"])
        assert _check(broad, "fileops", read, tmp_path).decision.name != "ALLOW"


def test_bash_naming_a_secret_never_auto_allows(tmp_path):
    for command in ("cat .env", "head -c 20 server.pem", "grep x .kube/config"):
        assert _check(_manager(tmp_path), "bash", {"command": command}, tmp_path).decision.name == "ASK"
        assert _check(_manager(tmp_path, skip=True), "bash", {"command": command}, tmp_path).decision.name == "DENY"
    assert _check(_manager(tmp_path), "bash", {"command": "ls"}, tmp_path).decision.name == "ALLOW"


def test_buffer_never_holds_a_secret_path():
    assert buffer_target("fileops", {"operation": "read", "path": ".env"}) is None
    assert buffer_target("edit", {"path": "a/id_rsa"}) is None
    assert buffer_target("fileops", {"operation": "read", "path": "a/b.txt"}) == "a/b.txt"


class _Asker:
    def __init__(self, answer):
        self.answer, self.requests = answer, []

    def ask(self, request):
        self.requests.append(request)
        return self.answer


def _gate(ws, answer):
    cfg = Config({"cli": {"unsafe_local_tools": True}, "permissions": {"allow_buffer_size": 1024}})
    gate = PermissionGate.from_config(cfg, workspace=str(ws), persist=False)
    asker = _Asker(answer)
    gate.set_asker(asker)
    return gate, asker


@pytest.mark.parametrize("answer", [ALLOW_ALWAYS, ALLOW_ALWAYS_FOLDER])
def test_answer_a_allows_this_exact_file_and_never_a_folder_or_the_buffer(tmp_path, monkeypatch, answer):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "cfg").mkdir()
    gate, asker = _gate(tmp_path, answer)
    read = ("fileops", {"operation": "read", "path": "cfg/.env"})
    assert gate.check(*read).allowed
    request = asker.requests[0]
    assert request.remember == "" and request.remember_folder == "" and "secret file" in request.reason
    assert len(gate.rules.buffer) == 0  # nothing stored in the buffer
    assert gate.rules.allow and "cfg/.env" in gate.rules.allow[0].text
    assert gate.check(*read).allowed and len(asker.requests) == 1  # the exact file: no second question
    assert gate.check("fileops", {"operation": "read", "path": "cfg/.env.local"}).allowed is True and len(asker.requests) == 2
    assert gate.check("fileops", {"operation": "read", "path": "cfg/other.txt"}).allowed and len(asker.requests) == 2


def test_answer_once_allows_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    gate, asker = _gate(tmp_path, ALLOW_ONCE)
    assert gate.check("fileops", {"operation": "read", "path": ".env"}).allowed
    assert gate.check("fileops", {"operation": "read", "path": ".env"}).allowed and len(asker.requests) == 2


def test_grep_over_a_folder_never_reads_secret_files(tmp_path, monkeypatch):
    from ai_runtime_rex.core.tools.fileops import FileOpsTool
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("TOPSECRET in a\n", encoding="utf-8")
    (tmp_path / ".env").write_text("TOPSECRET=1\n", encoding="utf-8")
    (tmp_path / "k.pem").write_text("TOPSECRET key\n", encoding="utf-8")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "c").write_text("TOPSECRET ssh\n", encoding="utf-8")
    (tmp_path / "env.example").write_text("TOPSECRET example\n", encoding="utf-8")
    for skip in (False, True):
        tool = FileOpsTool(Config({"cli": {"unsafe_local_tools": True, "skip_permissions": skip}}))
        out = str(tool.execute(operation="grep", pattern="TOPSECRET", path="."))
        assert "a.txt" in out and "env.example" in out
        assert ".env'" not in out and "k.pem" not in out
        assert (".ssh" not in out) == skip  # secret folders are skipped only while permissions are skipped
