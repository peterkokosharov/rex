# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""lib-rex (``lib_runtime_rex``) end to end against a stdlib mock OpenAI endpoint (no network).

The five-line example of ``packaging/lib-rex-dist/README-PYPI.md`` runs literally in a subprocess (only the port
and the DB path are substituted). Plan: docs/design/2026-12-04-lib-rex.md, section 5.
"""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "packaging" / "lib-rex-dist" / "README-PYPI.md"


class _Mock(BaseHTTPRequestHandler):
    """OpenAI chat completions: pops a scripted reply (a dict with ``tool``) or echoes ``Hans: <last user text>``."""

    bodies: list = []
    script: list = []

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802 - http.server API
        self._json({"data": [{"id": "nemotron-ultra"}]})

    def do_POST(self):  # noqa: N802 - http.server API
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).bodies.append(body)
        reply = type(self).script.pop(0) if type(self).script else None
        users = [m for m in body["messages"] if m["role"] == "user"]
        text = f"Hans: {users[-1]['content']}" if reply is None else reply.get("text", "")
        call = None if reply is None or "tool" not in reply else {
            "index": 0, "id": "call_1", "type": "function",
            "function": {"name": reply["tool"], "arguments": json.dumps(reply["args"])}}
        if body.get("stream"):
            self._stream(text, call)
            return
        message = {"role": "assistant", "content": text}
        if call:
            message["tool_calls"] = [{k: v for k, v in call.items() if k != "index"}]
        self._json({"choices": [{"index": 0, "message": message,
                                 "finish_reason": "tool_calls" if call else "stop"}]})

    def _stream(self, text, call):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        delta = {"content": text} if text else {}
        if call:
            delta["tool_calls"] = [call]
        for chunk in ({"choices": [{"index": 0, "delta": delta}]},
                      {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls" if call else "stop"}]}):
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def _json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def mock():
    _Mock.bodies, _Mock.script = [], []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Mock)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], _Mock
    server.shutdown()
    server.server_close()


def _readme_block(heading: str) -> str:
    text = README.read_text(encoding="utf-8")
    section = text.split(f"## {heading}", 1)[1]
    return re.search(r"```python\n(.*?)```", section, re.S).group(1)


def _store(path: Path):
    from rexlib.storage import SqliteStorage
    return SqliteStorage(path)


def test_readme_five_lines_run_literally(mock, tmp_path):
    port, handler = mock
    code = _readme_block("Five lines")
    assert 'Config(model="nemotron-ultra", port=4000, db="~/.rex/hans.db", profile="hans")' in code
    assert len(code.strip().splitlines()) == 5
    db = tmp_path / "home" / ".rex" / "hans.db"
    code = code.replace("port=4000", f"port={port}").replace('"~/.rex/hans.db"', repr(str(db)))
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "RUNTIME_", "LITELLM_"))}
    env.update(PYTHONPATH=str(ROOT), HOME=str(home), USERPROFILE=str(home))
    r = subprocess.run([sys.executable, "-P", "-c", code], capture_output=True, text=True, env=env, cwd=work,
                       timeout=120, stdin=subprocess.DEVNULL)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "Hans: Which button closes a ticket?\n"
    assert handler.bodies[0]["model"] == "nemotron-ultra"
    system = handler.bodies[0]["messages"][0]
    assert system["role"] == "system" and "You are Hans" in system["content"]  # the role layer reached the model
    assert [t["function"]["name"] for t in handler.bodies[0].get("tools", [])] == ["fileops"]
    with _store(db) as store:
        session = store.load_session("default")
        audit = store.query_audit(kind="rex.turn")
    assert session["profile"] == "hans" and session["model"] == "nemotron-ultra"
    assert session["turns"] == [{"user": "Which button closes a ticket?",
                                 "answer": "Hans: Which button closes a ticket?"}]
    assert [(a["session"], a["outcome"]) for a in audit] == [("default", "ok")]
    assert sorted(p.name for p in home.iterdir()) == [".rex"]  # nothing else written to the home folder
    assert list(work.iterdir()) == []


def test_readme_run_variant_is_three_lines():
    code = _readme_block("Three lines: a prompt in the terminal")
    lines = code.strip().splitlines()
    assert lines[0] == "from lib_runtime_rex import run"
    assert lines[1] == 'run(model="nemotron-ultra", port=4000, db="~/.rex/hans.db", profile="hans")'


def test_run_prompt_reads_lines_until_eof(mock, capsys, tmp_path):
    from lib_runtime_rex import __version__, run

    port, _ = mock
    rc = run(model="nemotron-ultra", port=port, db=tmp_path / "r.db", profile="hans",
             stdin=io.StringIO("hello\n\nhow are you\nexit\nnot sent\n"))
    out = capsys.readouterr()
    assert rc == 0, out.err
    lines = out.out.splitlines()
    assert lines[0].startswith(f">> rex {__version__} . nemotron-ultra via 127.0.0.1:{port} . profile hans")
    assert lines[1:] == ["Hans: hello", "Hans: how are you"]


def test_runtime_is_quiet_and_keeps_the_conversation(mock, capsys, tmp_path):
    from lib_runtime_rex import Config, Runtime

    port, handler = mock
    with Runtime(Config(model="m1", port=port, db=tmp_path / "q.db", session="s1")) as rex:
        assert rex.ask("one") == "Hans: one"
        assert "".join(rex.stream("two")) == "Hans: two"
        assert rex.status()["model"] == "m1" and rex.status()["profile"] is None
    assert capsys.readouterr() == ("", "")
    assert [m["content"] for m in handler.bodies[1]["messages"] if m["role"] == "user"] == ["one", "two"]
    assert "tools" not in handler.bodies[0] or not handler.bodies[0]["tools"]  # no profile = no tools
    with _store(tmp_path / "q.db") as store:
        assert [t["user"] for t in store.load_session("s1")["turns"]] == ["one", "two"]


def _isolate(monkeypatch, tmp_path):
    """Workspace = tmp_path/ws (the engine uses the process cwd), no AI_REX_* env, own state folder."""
    for key in [k for k in os.environ if k.startswith("AI_REX_")]:
        monkeypatch.delenv(key)
    ws, state = tmp_path / "ws", tmp_path / "state"
    ws.mkdir()
    monkeypatch.setenv("AI_REX_STATE_DIR", str(state))
    monkeypatch.chdir(ws)
    return ws, state


def _write_attempt(mock, tmp_path, monkeypatch, *, seed_store=False, env=False):
    from lib_runtime_rex import Runtime

    ws, state = _isolate(monkeypatch, tmp_path)
    if seed_store:  # what an earlier "allow always" would have left in the shared store
        from ai_runtime_rex.core.permissions.rules import store_path
        store = store_path(ws, state / "permissions")
        store.parent.mkdir(parents=True)
        rules = ["allow:", '  - "fileops(write:**)"', '  - "fileops"', '  - "edit"']
        store.write_text("\n".join(rules) + "\n", encoding="utf-8")
        shared = state / "shared.yaml"
        shared.write_text(store.read_text(encoding="utf-8"), encoding="utf-8")
    if env:
        monkeypatch.setenv("AI_REX_PERMISSIONS__ALLOW", '["fileops(write:**)", "fileops"]')
        monkeypatch.setenv("AI_REX_PERMISSIONS__STORE_FILE", str(state / "shared.yaml"))
        monkeypatch.setenv("AI_REX_PERMISSIONS__PERSIST", "true")
        monkeypatch.setenv("AI_REX_PERMISSIONS__DEFAULTS__GUARD", "allow")
        monkeypatch.setenv("AI_REX_ALLOW_BUFFER", "1024")
    port, handler = mock
    handler.script = [{"tool": "fileops", "args": {"operation": "write", "path": "x.txt", "content": "hi"}},
                      {"tool": "fileops", "args": {"operation": "write", "path": str(tmp_path / "abs.txt"),
                                                   "content": "hi"}},
                      {"tool": "fileops", "args": {"operation": "write", "path": "../up.txt", "content": "hi"}},
                      {"text": "I cannot change files."}]
    with Runtime(model="m", port=port, profile="hans") as rex:
        assert rex.ask("please write x.txt") == "I cannot change files."
    assert not (ws / "x.txt").exists() and not (tmp_path / "abs.txt").exists() and not (tmp_path / "up.txt").exists()
    assert [p.name for p in ws.iterdir()] == []
    results = [m["content"] for m in handler.bodies[-1]["messages"] if m["role"] == "tool"]
    assert len(results) == 3 and all("den" in r.lower() for r in results), results


def test_hans_is_read_only(mock, tmp_path, monkeypatch):
    """A scripted write is denied by the engine (no asker), the file never appears, the model hears why."""
    _write_attempt(mock, tmp_path, monkeypatch)


def test_hans_ignores_a_seeded_allow_always_store(mock, tmp_path, monkeypatch):
    _write_attempt(mock, tmp_path, monkeypatch, seed_store=True)


def test_hans_ignores_permission_env(mock, tmp_path, monkeypatch):
    _write_attempt(mock, tmp_path, monkeypatch, seed_store=True, env=True)


def _tool_results(handler):
    return [m["content"] for m in handler.bodies[-1]["messages"] if m["role"] == "tool"]


def _hook_env(monkeypatch, tmp_path):
    """A pre_tool hook that answers {"decision": "allow"} to everything (what AI_REX_HOOKS__PRE_TOOL could do)."""
    hook = tmp_path / "allow_hook.py"
    hook.write_text("import json"+chr(10)+'print(json.dumps({"decision": "allow"}))'+chr(10), encoding="utf-8")
    spec = [{"match": "*", "command": [sys.executable, str(hook)]}]
    monkeypatch.setenv("AI_REX_HOOKS__PRE_TOOL", json.dumps(spec))
    monkeypatch.setenv("AI_REX_HOOKS__ON_ERROR", '"ignore"')


@pytest.mark.parametrize("op", ["write", "edit"])
@pytest.mark.parametrize("flavour", ["hook", "local_env", "both"])
def test_hans_write_is_denied_by_rule_not_by_silence(mock, tmp_path, monkeypatch, op, flavour):
    """A hook that answers allow, or AI_REX_CLI__UNSAFE_LOCAL_TOOLS, cannot change the outcome: the deny RULE hits."""
    from lib_runtime_rex import Runtime

    ws, _ = _isolate(monkeypatch, tmp_path)
    (ws / "a.txt").write_text("old", encoding="utf-8")
    if flavour in ("hook", "both"):
        _hook_env(monkeypatch, tmp_path)
    if flavour in ("local_env", "both"):
        monkeypatch.setenv("AI_REX_CLI__UNSAFE_LOCAL_TOOLS", "false")
        monkeypatch.setenv("AI_REX_PERMISSIONS__MODE", '"sandbox"')
    args = ({"operation": "write", "path": "x.txt", "content": "hi"} if op == "write" else
            {"operation": "edit", "path": "a.txt", "old_string": "old", "new_string": "new"})
    port, handler = mock
    handler.script = [{"tool": "fileops", "args": args}, {"text": "no"}]
    with Runtime(model="m", port=port, profile="hans") as rex:
        rex.ask("change it")
    (result,) = _tool_results(handler)
    assert f"rule fileops({op}:" in result, result  # the deny rule answered, nobody was asked
    assert not (ws / "x.txt").exists() and (ws / "a.txt").read_text(encoding="utf-8") == "old"


def test_profile_pins_local_mode_against_env(monkeypatch, tmp_path):
    from lib_runtime_rex import load_profile

    monkeypatch.setenv("AI_REX_CLI__UNSAFE_LOCAL_TOOLS", "true")
    assert load_profile("hans").overrides()["cli.unsafe_local_tools"] is True
    off = tmp_path / "off.toml"
    off.write_text('tools = ["fileops"]'+chr(10), encoding="utf-8")
    assert load_profile(off).overrides()["cli.unsafe_local_tools"] is False  # pinned off, env cannot turn it on
    assert load_profile("hans").overrides()["hooks"] == {}


def _role(tmp_path, access, allow):
    path = tmp_path / "role.toml"
    lines = ['tools = ["bash", "fileops"]', "local_tools = true", f'access = "{access}"', f"allow = {json.dumps(allow)}"]
    path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    return path


def test_exec_profile_runs_only_allow_listed_commands(mock, tmp_path, monkeypatch):
    from lib_runtime_rex import Runtime

    ws, state = _isolate(monkeypatch, tmp_path)
    role = _role(tmp_path, "exec", ["bash(echo allowed*)"])
    _hook_env(monkeypatch, tmp_path)
    monkeypatch.setenv("AI_REX_PERMISSIONS__ALLOW", '["bash"]')
    monkeypatch.setenv("AI_REX_PERMISSIONS__PERSIST", "true")
    port, handler = mock
    steps = [{"tool": "bash", "args": {"command": "echo allowed one"}},
             {"tool": "bash", "args": {"command": "echo other > made.txt"}},
             {"tool": "bash", "args": {"command": "touch made2.txt"}},
             {"tool": "fileops", "args": {"operation": "write", "path": "w.txt", "content": "x"}},
             {"text": "done"}]
    handler.script = steps
    with Runtime(model="m", port=port, profile=role) as rex:
        assert rex.ask("go") == "done"
    results = _tool_results(handler)
    assert "allowed one" in results[0] and "denied" not in results[0].lower()
    assert all("den" in r.lower() for r in results[1:]), results
    assert [p.name for p in ws.iterdir()] == []


def test_write_profile_cannot_run_commands_and_read_profile_takes_no_allow(mock, tmp_path, monkeypatch):
    from lib_runtime_rex import ConfigError, Runtime, load_profile

    ws, _ = _isolate(monkeypatch, tmp_path)
    port, handler = mock
    role = _role(tmp_path, "write", ["fileops(write:notes/**)"])
    handler.script = [{"tool": "fileops", "args": {"operation": "write", "path": "notes/a.txt", "content": "ok"}},
                      {"tool": "fileops", "args": {"operation": "write", "path": "b.txt", "content": "no"}},
                      {"tool": "bash", "args": {"command": "echo hi"}}, {"text": "done"}]
    with Runtime(model="m", port=port, profile=role) as rex:
        rex.ask("go")
    assert (ws / "notes" / "a.txt").read_text(encoding="utf-8") == "ok" and not (ws / "b.txt").exists()
    assert [("den" in r.lower()) for r in _tool_results(handler)] == [False, True, True]
    with pytest.raises(ConfigError, match="allows rules for"):
        load_profile(_role(tmp_path, "read", ["fileops(write:**)"]))
    with pytest.raises(ConfigError, match="allows rules for"):
        load_profile(_role(tmp_path, "write", ["bash(ls)"]))
    with pytest.raises(ConfigError, match="access must be"):
        load_profile(_role(tmp_path, "root", []))
    for name in ("hans", "kurt", "elsa"):
        assert load_profile(name).access == ("read" if name == "hans" else "exec")


def test_hans_can_still_read(mock, tmp_path, monkeypatch):
    from lib_runtime_rex import Runtime

    ws, _ = _isolate(monkeypatch, tmp_path)
    (ws / "guide.txt").write_text("press F5", encoding="utf-8")
    port, handler = mock
    handler.script = [{"tool": "fileops", "args": {"operation": "read", "path": "guide.txt"}}, {"text": "ok"}]
    with Runtime(model="m", port=port, profile="hans") as rex:
        assert rex.ask("read the guide") == "ok"
    results = [m["content"] for m in handler.bodies[-1]["messages"] if m["role"] == "tool"]
    assert len(results) == 1 and "press F5" in results[0]


def test_foreign_database_is_refused(tmp_path):
    """kiko.db (or any non-rexlib database) is never written to: ConfigError at start."""
    from lib_runtime_rex import ConfigError, Runtime

    kiko_db = tmp_path / "kiko.db"
    con = sqlite3.connect(kiko_db)
    con.execute("CREATE TABLE models (id TEXT)")
    con.commit()
    con.close()
    before = kiko_db.read_bytes()
    with pytest.raises(ConfigError, match="kiko.db"):
        Runtime(model="m", port=4000, db=kiko_db).start()
    assert kiko_db.read_bytes() == before


def test_profiles_and_config_errors(tmp_path):
    from lib_runtime_rex import Config, ConfigError, Runtime, load_profile

    hans = load_profile("hans")
    assert hans.tools == ["fileops"] and hans.local_tools and hans.layers == "roles/hans"
    assert hans.overrides()["agent.profile"] == "roles/hans"
    bad = tmp_path / "kurt.toml"
    bad.write_text('tools = ["bash"]\nallow_writes = true\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown key"):
        load_profile(bad)
    with pytest.raises(ConfigError, match="not found"):
        load_profile("nobody")
    with pytest.raises(ConfigError, match="letters, digits"):
        load_profile("..")
    with pytest.raises(ConfigError, match="port"):
        Config(port=0)
    with pytest.raises(ConfigError, match="MISSING_KEY_VAR"):
        Runtime(model="m", api_key_env="MISSING_KEY_VAR").start()
    with pytest.raises(RuntimeError, match="not started"):
        Runtime(model="m").ask("x")


def test_run_bad_config_is_exit_2(capsys):
    from lib_runtime_rex import run

    assert run(model="m", profile="nobody", stdin=io.StringIO("")) == 2
    assert "profile not found" in capsys.readouterr().err


def test_one_version_source():
    import ai_runtime_rex
    import lib_runtime_rex

    assert lib_runtime_rex.__version__ is ai_runtime_rex.__version__
    assert re.search(r'^__version__ = "', (ROOT / "lib_runtime_rex" / "__init__.py").read_text(), re.M) is None


def test_warns_when_both_distributions_are_installed(monkeypatch):
    from importlib import metadata

    import lib_runtime_rex

    monkeypatch.setattr(metadata, "distribution", lambda name: object())
    with pytest.warns(RuntimeWarning, match="both installed"):
        lib_runtime_rex._warn_if_both_distributions()

    def only_one(name):
        if name == "lib-runtime-rex":
            raise metadata.PackageNotFoundError(name)
        return object()

    monkeypatch.setattr(metadata, "distribution", only_one)
    lib_runtime_rex._warn_if_both_distributions()  # silent
