# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, opencode/iceman-free
# Licensed under MIT License
"""TUI step C1: the chat of ``rex cli``. A fake engine child (``tests/fakes/fake_engine_jsonl.py``, scripted JSONL)
drives the real ``RexApp`` on a headless terminal: a prompt is answered, tool rows appear, the permission dialog's
answers reach the child on the wire (allow once / for the session / deny / Esc), Ctrl+C stops a turn, a queued
message, the child dies with the UI (also a deaf one), a backend that is down and an engine that dies at start give
a clear message, and the layout does not move. Nothing opens a visible window; nothing touches a real backend."""
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("py_vision_free")

from py_vision_free import Command  # noqa: E402
from py_vision_free.events import command_event, key_event, key_spec, paste_event  # noqa: E402
from py_vision_free.platform.headless import HeadlessTerminal  # noqa: E402
from py_vision_free.testing import FakeClock  # noqa: E402

from ai_runtime_rex.cli import app as rex_app  # noqa: E402
from ai_runtime_rex.appkit import engine_child
from ai_runtime_rex.cli import launch  # noqa: E402
from ai_runtime_rex.appkit.engine_child import ChatOptions, ChildLauncher, EngineChild  # noqa: E402

FAKE = Path(__file__).resolve().parent / "fakes" / "fake_engine_jsonl.py"
WAIT = 25.0


class FakeLauncher(ChildLauncher):
    """A launcher whose child is the scripted fake engine; no ``--show-config``, no real probe."""

    def __init__(self, tmp_path, probe=(True, "HTTP 200"), env=None):
        super().__init__(ChatOptions("fake-model", "http://127.0.0.1:4000", str(tmp_path)),
                         rows_fn=dict, probe_fn=lambda url: probe, environ={}, cwd=str(tmp_path))
        self.log = tmp_path / "engine.log"
        self.extra_env = env or {}

    def make(self, settings, on_event, on_exit):
        env = {k: v for k, v in os.environ.items() if not k.startswith("AI_REX_")}
        env.update({"FAKE_ENGINE_LOG": str(self.log), **self.extra_env})
        return EngineChild([sys.executable, str(FAKE)], env, settings.workspace, on_event, on_exit)

    def wire(self):
        """The lines the fake engine received (the first one is its own pid/argv)."""
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]


class Driver:
    """Single-threaded pump of a ``RexApp`` on a headless terminal; the child and its reader threads are real."""

    def __init__(self, tmp_path, width=100, height=30, **kw):
        self.launcher = FakeLauncher(tmp_path, **kw)
        self.term = HeadlessTerminal(width, height)
        self.app = rex_app.RexApp(self.term, self.launcher)
        self.clock = FakeClock()
        self.app.clock = self.clock
        self.chat = self.app.chat
        self.app.running = True
        self.app.screen.dirty = True
        self.chat.start()

    def pump(self, n=1):
        for _ in range(n):
            self.app.pump(0)

    def rows(self):
        self.app.redraw()
        return self.app.screen.back.snapshot()

    def text(self):
        return "\n".join(self.rows())

    def flat(self):
        """The screen as one line of words: frame, scroll bar and row breaks removed (for wrapped notices)."""
        rows = [r.strip("║▲▼▒░ ") for r in self.rows()[2:-5]]
        return " ".join(" ".join(rows).split())

    def until(self, cond, what="condition"):
        end = time.monotonic() + WAIT
        while time.monotonic() < end:
            self.app.pump(0)
            if cond():
                return
            time.sleep(0.01)
        raise AssertionError(f"timeout waiting for {what}; screen:\n{self.text()}\nwire: {self.launcher.wire()}")

    def ready(self):
        self.until(lambda: "idle" in self.rows()[-1], "the engine to be ready")

    def press(self, spec):
        self.term.feed_events(key_event(*key_spec(spec)))
        self.pump(2)

    def say(self, text):
        self.term.feed_events(paste_event(text))
        self.pump(2)
        self.press("Enter")

    def wire_types(self):
        return [m.get("type") for m in self.launcher.wire()[1:]]

    def answer_permission(self, *keys):
        """Feed the keys the permission box will see (after its input grace), and keep a screenshot of the box."""
        shots = []
        original = self.chat._ask_permissions

        def wrapped():
            self.term.feed_script([self.clock.past_grace(), lambda: shots.append(self.text()),
                                   *[key_event(*key_spec(k)) for k in keys]])
            original()
        self.chat._ask_permissions = wrapped
        return shots

    def close(self):
        self.chat.close()


@pytest.fixture
def drv(tmp_path):
    made = []

    def make(**kw):
        d = Driver(tmp_path, **kw)
        made.append(d)
        return d
    yield make
    for d in made:
        d.close()


def test_the_prompt_is_answered_and_the_reply_is_shown(drv):
    d = drv()
    d.ready()
    assert "fake-model" in d.rows()[-1] and "kiko :4000" in d.rows()[-1]
    d.say("hello")
    d.until(lambda: "Hello world" in d.text() and "idle" in d.rows()[-1], "the reply")
    text = d.text()
    assert "you" in text and "rex" in text
    assert "ctx 42%" in d.rows()[-1]
    assert {"type": "chat", "text": "hello"} in d.launcher.wire()


def test_a_tool_call_is_one_row_with_its_result(drv):
    d = drv()
    d.ready()
    d.say("tool")
    d.until(lambda: "tool done" in d.text(), "the tool turn")
    row = next(r for r in d.rows() if "bash" in r)
    assert "ls -la" in row and row.count("ok") >= 1
    d.say("toolfail")
    d.until(lambda: "FAILED: exit 1" in d.text(), "the failed tool row")


def test_a_long_reply_is_word_wrapped_inside_the_window(drv):
    d = drv(width=60, height=25)
    d.ready()
    words = " ".join(f"word{i}" for i in range(60))
    d.say(words)
    d.until(lambda: "word59" in d.text(), "the wrapped echo")
    rows = d.rows()
    assert all(len(r) == 60 for r in rows)
    assert sum("word" in r for r in rows) >= 4  # the same text, on several rows, no word cut in two
    assert all(not r.strip(" │║").endswith("wor") for r in rows)


def test_the_layout_does_not_move(drv):
    d = drv()
    d.ready()

    def skeleton():
        rows = d.rows()
        return rows[0].split(), rows[-6].count("─"), rows[-2][:2], rows[-1].index("│"), rows[-1].rindex("│")

    before = skeleton()
    assert "Enter send" in d.rows()[-6] and before[0][0] == "▟▛"
    d.say("hello")
    d.until(lambda: "Hello world" in d.text(), "the reply")
    d.say("tool")
    d.until(lambda: "tool done" in d.text(), "the tool turn")
    assert skeleton() == before
    d.term.resize(80, 25)
    d.pump(3)
    rows = d.rows()
    assert len(rows) == 25 and "Enter send" in rows[-6] and rows[0].split()[0] == "▟▛"
    assert "Hello world" in d.text() and "idle" in rows[-1]


@pytest.mark.parametrize("keys, decision, shows", [
    (["Alt+O"], "allow_once", "tool_start"), (["Alt+S"], "allow_always", "tool_start"),
    (["Alt+D"], "deny", "denied"), (["Esc"], "deny", "denied"),
], ids=["allow-once", "allow-session", "deny", "esc-is-deny"])
def test_the_permission_dialog_answers_on_the_wire(drv, keys, decision, shows):
    d = drv()
    d.ready()
    shots = d.answer_permission(*keys)
    d.say("ask")
    d.until(lambda: f"asked:{decision}" in d.text() or d.chat.busy is False and shots, "the answered turn")
    d.until(lambda: any(m.get("type") == "permission_reply" for m in d.launcher.wire()), "the reply on the wire")
    reply = next(m for m in d.launcher.wire() if m.get("type") == "permission_reply")
    assert reply == {"type": "permission_reply", "id": "perm-1", "decision": decision}
    box = shots[0]
    assert "rex asks: bash" in box and "rm -rf build" in box and "commands always ask" in box
    assert "Deny" in box and "Allow once" in box and "Allow for session" in box
    d.until(lambda: "idle" in d.rows()[-1], "idle again")
    assert ("rm -rf build" in d.text()) == (decision != "deny")  # a tool row only when it was allowed
    assert ("denied" in d.text()) == (decision == "deny")


def test_a_key_pressed_before_the_box_opened_never_answers_it(drv):
    d = drv()
    d.ready()
    shots = d.answer_permission()  # no answer key: the box drains and denies
    d.say("ask")
    d.until(lambda: any(m.get("type") == "permission_reply" for m in d.launcher.wire()), "the reply")
    assert [m["decision"] for m in d.launcher.wire() if m.get("type") == "permission_reply"] == ["deny"]
    assert shots


def test_ctrl_c_stops_the_turn(drv):
    d = drv()
    d.ready()
    d.say("slow")
    d.until(lambda: "working" in d.text() and "thinking" in d.rows()[-1], "the running turn")
    d.press("Ctrl+C")
    d.until(lambda: "stopped" in d.text() and "idle" in d.rows()[-1], "the stopped turn")
    assert "stop" in d.wire_types()


def test_esc_stops_too_and_the_chat_menu_item_works(drv):
    d = drv()
    d.ready()
    d.say("slow")
    d.until(lambda: "working" in d.text(), "the running turn")
    d.app.handle_own_command(command_event(rex_app.CM_STOP))
    d.until(lambda: "idle" in d.rows()[-1] and "stopped" in d.text(), "stopped by the menu item")
    d.say("slow")
    d.until(lambda: "thinking" in d.rows()[-1], "the second turn")
    d.press("Esc")
    d.until(lambda: "idle" in d.rows()[-1], "stopped by Esc")
    assert d.wire_types().count("stop") == 2


def test_a_message_sent_while_busy_is_queued_then_sent(drv):
    d = drv()
    d.ready()
    d.say("pause")
    d.until(lambda: "thinking" in d.rows()[-1], "the busy state")
    d.say("second")
    assert "you (queued)" in d.text()
    d.until(lambda: "echo: second" in d.text(), "the queued message to be answered")
    assert "you (queued)" not in d.text()
    assert [m["text"] for m in d.launcher.wire() if m.get("type") == "chat"] == ["pause", "second"]


def test_stop_returns_a_queued_message_to_the_prompt(drv):
    d = drv()
    d.ready()
    d.say("slow")
    d.until(lambda: "working" in d.text(), "the running turn")
    d.say("later")
    d.press("Ctrl+C")
    d.until(lambda: "idle" in d.rows()[-1], "idle")
    assert "you (not sent)" in d.text() and "later" in d.chat.prompt.value
    assert [m["text"] for m in d.launcher.wire() if m.get("type") == "chat"] == ["slow"]


def test_reset_and_unknown_slash_command(drv):
    d = drv()
    d.ready()
    d.say("/reset")
    d.until(lambda: "conversation reset" in d.text(), "reset_ok")
    d.say("/nope")
    assert "unknown command /nope" in d.flat() and "reset" in d.wire_types()


def test_an_error_event_is_shown_and_ends_the_turn(drv):
    d = drv()
    d.ready()
    d.say("boom")
    d.until(lambda: "error: HTTP 502" in d.text() and "idle" in d.rows()[-1], "the error")


def test_an_error_mid_turn_is_a_notice_and_only_final_ends_the_turn(drv):
    d = drv()
    d.ready()
    d.say("lateerr")
    d.until(lambda: "unknown permission id" in d.text(), "the error notice")
    assert "idle" not in d.rows()[-1]  # still the same turn
    d.say("second")
    assert "you (queued)" in d.text()
    d.until(lambda: "echo: second" in d.text() and "idle" in d.rows()[-1], "the queued message after final")
    chats = [m["text"] for m in d.launcher.wire() if m.get("type") == "chat"]
    assert chats == ["lateerr", "second"]
    assert d.wire_types().count("chat") == 2


def test_a_launcher_that_cannot_make_the_engine_shows_a_message_and_the_ui_runs(drv, monkeypatch):
    def broken(self, settings, on_event, on_exit):
        raise OSError("no such engine")
    monkeypatch.setattr(FakeLauncher, "make", broken)
    d = drv()
    d.until(lambda: "could not start the engine" in d.flat(), "the start-failure message")
    assert "OSError: no such engine" in d.flat() and "engine down" in d.rows()[-1]
    d.say("hello")
    d.pump(2)
    assert "the engine is still starting" in d.flat() or "the engine is not running" in d.flat()


def test_cyrillic_goes_in_and_out_as_utf8(drv):
    d = drv()
    d.ready()
    d.say("здравей")
    d.until(lambda: "echo: здравей" in d.text() and "idle" in d.rows()[-1], "the Cyrillic echo")
    assert {"type": "chat", "text": "здравей"} in d.launcher.wire()


def test_backend_down_is_a_message_not_a_crash(drv):
    d = drv(probe=(False, "http://127.0.0.1:4000/health: connection refused"))
    d.until(lambda: "not reachable" in d.flat(), "the backend message")
    text = d.flat()
    assert "connection refused" in text and "start your backend" in text
    assert "kiko :4000" in d.rows()[-1]
    d.ready()  # the engine still starts: the backend may come up later
    d.say("hello")
    d.until(lambda: "Hello world" in d.text(), "a turn after the message")


def test_engine_that_dies_at_start_says_why(drv):
    d = drv(env={"FAKE_ENGINE_DIE": "1"})
    d.until(lambda: "the engine stopped (exit code 3)" in d.flat(), "the engine-stopped message")
    assert "api_key is not set" in d.flat(), "the reason the engine printed comes with the exit status"
    assert "engine down" in d.rows()[-1]
    d.say("hello")
    d.pump(2)
    assert "the engine is not running" in d.flat()
    assert "hello" in d.chat.prompt.value  # the text is not lost


def test_slash_exit_ends_the_loop_and_kills_the_child(tmp_path):
    launcher = FakeLauncher(tmp_path)
    term = HeadlessTerminal(100, 30)
    app = rex_app.RexApp(term, launcher)
    chat = app.chat

    def when_started():  # runs on the UI thread inside the loop, once the child has been started
        end = time.monotonic() + WAIT
        while (chat.engine is None or not chat.engine.alive) and time.monotonic() < end:
            time.sleep(0.01)
        term.feed_events(paste_event("/exit"), key_event("Enter"))
    term.feed_script([when_started])
    runner = threading.Thread(target=app.run, daemon=True)
    runner.start()
    runner.join(WAIT)
    assert not runner.is_alive(), "/exit did not end the loop"
    assert chat.engine.proc.poll() is not None, "the engine child is still running"
    assert term.stopped


def test_alt_x_also_stops_a_deaf_child_by_killing_it(tmp_path, monkeypatch):
    monkeypatch.setattr(engine_child, "CLOSE_GRACE", 0.3)
    launcher = FakeLauncher(tmp_path, env={"FAKE_ENGINE_DEAF": "1"})
    term = HeadlessTerminal(100, 30)
    app = rex_app.RexApp(term, launcher)
    chat = app.chat

    def when_started():
        end = time.monotonic() + WAIT
        while (chat.engine is None or not chat.engine.alive) and time.monotonic() < end:
            time.sleep(0.01)
        term.feed_events(key_event(*key_spec("Alt+X")))
    term.feed_script([when_started])
    runner = threading.Thread(target=app.run, daemon=True)
    runner.start()
    runner.join(WAIT)
    assert not runner.is_alive()
    assert chat.engine.proc.poll() is not None, "the deaf child was not killed"


@pytest.mark.skipif(os.name != "nt", reason="job objects are Windows only")
def test_on_windows_the_child_is_in_a_kill_on_close_job(tmp_path):
    launcher = FakeLauncher(tmp_path)
    child = launcher.make(launcher.settings(), lambda ev: None, lambda code, err: None)
    child.start()
    try:
        assert child.group.has_job
    finally:
        child.close(0.2)
    assert child.proc.poll() is not None


def test_menus_not_built_still_say_not_implemented_and_stop_is_silent_when_idle(drv, monkeypatch):
    d = drv()
    d.ready()
    shown = []
    monkeypatch.setattr(rex_app, "message_box", lambda program, text, title: shown.append(text))
    d.app.handle_own_command(command_event(rex_app.CM_FIND))
    d.app.handle_own_command(command_event(rex_app.CM_MODEL))
    d.app.handle_own_command(command_event(rex_app.CM_STOP))
    assert shown == ["Find: not implemented yet", "Switch model: not implemented yet"]
    assert Command.QUIT not in rex_app.LATER and rex_app.CM_STOP not in rex_app.LATER


# ---- the pure parts: what the child is started with ------------------------------------------------

def test_settings_flag_beats_rex_config_beats_default():
    rows = {"base_url": "http://10.0.0.5:9000   [rex.config]", "model": "opus   [rex.config]"}
    got = engine_child.resolve_settings(ChatOptions(), rows, "/w")
    assert (got.model, got.base_url, got.workspace) == ("opus", "http://10.0.0.5:9000", "/w")
    got = engine_child.resolve_settings(ChatOptions("haiku", "http://h:1", "/x"), rows, "/w")
    assert (got.model, got.base_url, got.workspace) == ("haiku", "http://h:1", "/x")
    got = engine_child.resolve_settings(ChatOptions(), {}, "/w")
    assert (got.model, got.base_url) == ("sonnet", "http://127.0.0.1:4000")


def test_the_child_command_has_no_secret_and_the_key_goes_through_the_environment():
    settings = engine_child.EngineSettings("sonnet", "http://127.0.0.1:4000", "/w")
    cmd = engine_child.build_command(settings, "py")
    assert cmd == ["py", "-P", "-m", "runtime", "--jsonl", "--base-url", "http://127.0.0.1:4000", "--model",
                   "sonnet", "--cwd", "/w"]
    env = engine_child.build_env(settings, {"KIKO_API_KEY": "  s3cret  "})
    assert env["AI_REX_LITELLM__API_KEY"] == "s3cret" and "s3cret" not in " ".join(cmd)
    assert str(Path(engine_child.__file__).resolve().parent.parent.parent) in env["PYTHONPATH"].split(os.pathsep)
    assert engine_child.build_env(settings, {})["AI_REX_LITELLM__API_KEY"] == engine_child.NO_KEY
    remote = engine_child.EngineSettings("m", "https://api.example.com/v1", "/w")
    assert "AI_REX_LITELLM__API_KEY" not in engine_child.build_env(remote, {})  # the engine says what is missing
    assert "--local-tools" in engine_child.build_command(engine_child.EngineSettings("m", "u", "/w", True))


@pytest.mark.parametrize("url, label", [
    ("http://127.0.0.1:4000", "kiko :4000"), ("http://localhost:4000/v1", "kiko :4000"),
    ("http://127.0.0.1:9000", "127.0.0.1:9000"), ("https://api.example.com", "api.example.com"),
])
def test_backend_label(url, label):
    assert engine_child.backend_label(url) == label


def test_tool_summary_picks_the_useful_argument():
    from ai_runtime_rex.cli.chat import tool_summary
    assert tool_summary({"command": "git status"}) == "git status"
    assert tool_summary({"x": 1, "path": "a/b.py"}) == "a/b.py"
    assert tool_summary({"other": "v"}) == "v" and tool_summary({}) == "" and tool_summary(None) == ""
    assert len(tool_summary({"command": "x" * 500})) == 70


def test_cli_options_are_parsed():
    from ai_runtime_rex.cli import main as tui
    args = tui.parse_args(["--model", "opus", "--base-url", "http://h:1", "--workspace", "/w", "--local-tools"])
    assert (args.model, args.base_url, args.workspace, args.local_tools) == ("opus", "http://h:1", "/w", True)
    assert tui.parse_args([]).model == ""


def test_rex_help_cli_says_chat_works():
    assert launch.STATUS["cli"] == "works: chat; menus partly not implemented yet"
