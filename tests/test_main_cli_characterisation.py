# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License

"""Characterisation tests for ``runtime/__main__.py`` (cleanup plan step 10), written against the code before the
split: ``--help`` text, the argument table, ``main()`` dispatch (acp / skills / profile / --jsonl / --acp /
one-shot / prompt / REPL), one-shot runs with a fake LLM, ``--show-config``, error exits and messages, the REPL
slash commands and the REPL line loop, and that the module-level state (``_REPL_LOOP``, ``_ASKER``,
``_MODEL_CACHE``, ...) set on ``runtime.__main__`` reaches the code that reads it.

The golden file ``tests/fixtures/main_cli_golden.json`` holds the exact output of the old code; regenerate it only
on purpose with ``REX_WRITE_GOLDEN=1``.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

import runtime.__main__ as cli
from ai_runtime_rex.core.config import Config
from ai_runtime_rex.core.llm import ChatCompletionChunk

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests" / "fixtures" / "main_cli_golden.json"
WRITE = os.environ.get("REX_WRITE_GOLDEN") == "1"
_RESULTS: dict = {}

REX_CONFIG = """\
[backend]
default = local

[backend.local]
provider = openai
base_url = http://127.0.0.1:4555/v1
model = file-model
timeout = 42
context_window = 50000

[backend.paid]
base_url = https://api.example.test/v1
model = paid-model
api_key_env = REX_CHAR_KEY
max_tokens = 1234

[tools]
shell = bash

[permissions]
allow_buffer_size = 77
"""


def _golden() -> dict:
    if GOLDEN.exists():
        return json.loads(GOLDEN.read_text(encoding="utf-8"))
    return {}


# argparse prints differently before Python 3.13: option lines "-m MODEL, --model MODEL" (3.13: "-m, --model MODEL"),
# quoted "choose from 'a', 'b'" values, and a different usage wrap point. The golden is the 3.13+ text; help and
# argument-error text is compared after normalising exactly those three things (the options, metavars, choices and
# messages stay pinned word for word).
ARGPARSE_TEXT = ("help", "argerr")


def normalise_argparse(text: str) -> str:
    text = " ".join(text.split())                                    # wrapping: every whitespace run is one space
    text = re.sub(r"(?<=\w-) (?=\w)", "", text)                      # a line broken after a hyphen ("built- in")
    text = re.sub(r"(?<![\w-])(--?[\w-]+) (\S+), (--[\w-]+) \2(?=\s|$)", r"\1, \3 \2", text)   # "-m M, --model M" / "--cwd DIR, --workspace DIR" (3.12)
    return re.sub(r"(choose from )('[^']*'(?:, '[^']*')*)", lambda m: m.group(1) + m.group(2).replace("'", ""), text)


def test_normaliser_ignores_wrapping_and_old_option_style():
    new = "  -m, --model MODEL    allow every ask (deny rules and built-in refusals stay);\n                        dangerous, trusted workspaces only\n"
    old = "  -m MODEL, --model MODEL\n                        allow every ask (deny rules and built-\n                        in refusals stay); dangerous,\n                        trusted workspaces only\n"
    assert normalise_argparse(old) == normalise_argparse(new)
    assert normalise_argparse(old) != normalise_argparse(new.replace("refusals", "refusal"))
    assert normalise_argparse("--cwd DIR, --workspace DIR Run") == normalise_argparse("--cwd, --workspace DIR Run")


def expected(name: str):
    return _golden()[name]


def same_as_golden(name: str, value) -> bool:
    want = expected(name)
    if name.startswith(ARGPARSE_TEXT):
        norm = lambda v: normalise_argparse(v) if isinstance(v, str) else [norm(x) for x in v] if isinstance(v, list) else v  # noqa: E731
        return norm(value) == norm(want)
    return value == want


def check(name: str, value) -> None:
    """Compare ``value`` with the golden entry ``name`` (or record it when REX_WRITE_GOLDEN=1)."""
    value = json.loads(json.dumps(value, default=str))
    if WRITE:
        data = _golden()
        data[name] = value
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return
    assert name in _golden(), f"golden entry {name} missing"
    assert same_as_golden(name, value), f"{name}: differs from the golden"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith(("AI_REX_", "LITELLM_", "RUNTIME_")) or key in (
                "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "REX_CHAR_KEY"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("COLUMNS", "100")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_REPL_LOOP", None)
    monkeypatch.setattr(cli, "_ASKER", None)
    monkeypatch.setattr(cli, "migrate_legacy_config", lambda: None)
    monkeypatch.setattr(cli, "set_quiet", lambda quiet: None)


class FakeLLM:
    def __init__(self, text="ok"):
        self.default_model = "fake-model"
        self.text = text
        self.seen = []

    def context_window(self, model=None):
        return 100_000

    def chat_completion(self, messages, **kwargs):
        self.seen.append(kwargs)
        yield ChatCompletionChunk(id="1", model=self.default_model, created=0,
                                  choices=[{"delta": {"content": self.text}, "finish_reason": "stop"}])


class _TTY(io.StringIO):
    def isatty(self):
        return True


def _norm(text: str, tmp_path: Path) -> str:
    """Output with the tmp folder as <TMP>, '/' after it, the allow-buffer file hash hidden and LF line ends."""
    for form in (str(tmp_path), tmp_path.as_posix()):
        text = text.replace(form, "<TMP>")
    text = re.sub(r"\.ai-rex[\\/]allow-buffer[\\/][0-9a-f]+\.json", ".ai-rex/allow-buffer/<HASH>.json", text)
    return text.replace("<TMP>\\", "<TMP>/").replace("\r\n", "\n")


def run_main(monkeypatch, tmp_path, *argv, stdin=None, stderr=None):
    """Run ``main()`` in-process; returns (exit code, stdout, stderr) with tmp paths normalised."""
    out, err = io.StringIO(), stderr if stderr is not None else io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(sys, "stdin", stdin if stdin is not None else io.StringIO(""))
    monkeypatch.setattr(sys, "argv", ["ai-rex", *argv])
    real_which = shutil.which  # the goldens assume no `docker` command (tool mode "local"); CI runners have one
    monkeypatch.setattr(shutil, "which", lambda name, *a, **kw: None if name == "docker" else real_which(name, *a, **kw))
    try:
        code = cli.main()
    except SystemExit as exc:
        code = exc.code
    return code, _norm(out.getvalue(), tmp_path), _norm(err.getvalue(), tmp_path)


def _write_config(tmp_path: Path, name="rex.config", text=REX_CONFIG) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


# --- --help, --version, argument table -----------------------------------------------------------------------

def test_help_text_in_process(monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    check("help", cli.create_parser().format_help())


def test_help_from_python_m_runtime(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("AI_REX_", "RUNTIME_", "LITELLM_"))}
    env.update(PYTHONPATH=str(ROOT), COLUMNS="100")
    r = subprocess.run([sys.executable, "-P", "-m", "runtime", "--help"], capture_output=True, env=env,
                       cwd=tmp_path, timeout=60, stdin=subprocess.DEVNULL)
    assert r.returncode == 0
    assert WRITE or same_as_golden("help", r.stdout.decode("utf-8").replace("\r\n", "\n"))


def test_version(monkeypatch, tmp_path):
    code, out, err = run_main(monkeypatch, tmp_path, "--version")
    assert code == 0
    assert out == f"ai-rex {cli.core.__version__}\n"


ARGV_TABLE = [
    [],
    ["hello", "world"],
    ["-i", "text", "-f", "in.txt", "-o", "out.txt", "--append"],
    ["--input=text", "--input-file=-", "--output=-"],
    ["-m", "haiku", "-p", "4001", "--base-url", "http://h:1/v1", "--provider", "anthropic"],
    ["--api-key-env", "MY_KEY", "--system", "@sys.txt", "--profile", "programming/java", "--profile", "base"],
    ["--max-tokens", "100", "--temperature", "0.5", "--timeout", "12.5", "--no-tools"],
    ["--session", "s-1", "--continue", "--non-interactive"],
    ["--cwd", "d"], ["--workspace", "d"],
    ["--stream", "--no-stream", "--json", "-vv", "-q"],
    ["--log-file", "l.txt", "--log-format", "json"],
    ["--jsonl"], ["--ui-jsonl"], ["--acp"],
    ["--mcp-config", "a.json", "--mcp-config", "b.json", "--mcp", "d=python s.py", "--no-mcp",
     "--mcp-allow", "d__*", "--mcp-trust-readonly"],
    ["--shell", "powershell", "--allow-buffer", "10", "--allow-buffer-list"],
    ["--unsafe-local-tools"], ["--local-tools"],
    ["--config", "x.config", "--backend", "paid", "--show-config", "--env-file", ".env"],
    ["-v", "--", "-i", "not a flag"],
]


@pytest.mark.parametrize("argv", ARGV_TABLE, ids=[" ".join(a) or "(none)" for a in ARGV_TABLE])
def test_argument_table(argv):
    ns = vars(cli.create_parser().parse_args(argv))
    check("args " + json.dumps(argv), {k: (str(v) if isinstance(v, Path) else v) for k, v in ns.items()})


BAD_ARGV = [["--provider", "foo"], ["--port", "abc"], ["--log-format", "xml"], ["--shell", "zsh"],
            ["--max-tokens"], ["--temperature", "warm"], ["--nope"]]


@pytest.mark.parametrize("argv", BAD_ARGV, ids=[" ".join(a) for a in BAD_ARGV])
def test_argument_errors(monkeypatch, tmp_path, argv):
    code, out, err = run_main(monkeypatch, tmp_path, *argv)
    check("argerr " + json.dumps(argv), [code, out, err])


def test_flag_arity_and_launch_lines():
    check("flag_arity", dict(sorted(cli._flag_arity().items())))
    lines = ["--timeout 600", "--timeout", "-m haiku --no-tools", "--bogus", "-", "ai-rex", "ai-rex --timeout 5",
             "ai-rex keeps crashing, why?", "C:\\bin\\ai-rex.cmd --timeout 600", "./ai-rex.sh", " --timeout 600",
             "\"ai-rex.exe\" x", "hello", "", "/say hi", "-i=x"]
    check("launch_lines", {line: cli.looks_like_launch_line(line) for line in lines})
    check("forced_text", {line: cli.forced_text(line) for line in ["/say hi", "/say", "/say\tx", "/sayhi", " /say  y "]})


# --- main() dispatch -----------------------------------------------------------------------------------------

def test_acp_subcommand(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr("ai_runtime_rex.core.acp.main", lambda argv: seen.append(argv) or 7)
    assert run_main(monkeypatch, tmp_path, "acp", "--x")[0] == 7
    assert seen == [["--x"]]


def test_skills_and_profile_subcommands(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "get_config", lambda: "CFG")
    monkeypatch.setattr("ai_runtime_rex.core.skills.cli.run_skills", lambda argv, cfg: seen.append(("skills", argv, cfg)) or 3)
    monkeypatch.setattr("ai_runtime_rex.core.profiles.cli.run_profile",
                        lambda argv, cfg: seen.append(("profile", argv, cfg)) or 4)
    assert run_main(monkeypatch, tmp_path, "skills")[0] == 3
    assert run_main(monkeypatch, tmp_path, "skills", "show", "x")[0] == 3
    assert run_main(monkeypatch, tmp_path, "profile", "show")[0] == 4
    assert seen == [("skills", [], "CFG"), ("skills", ["show", "x"], "CFG"), ("profile", ["show"], "CFG")]


def test_protocol_mode_sets_quiet(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "set_quiet", seen.append)
    monkeypatch.setattr("ai_runtime_rex.core.cli.run_jsonl", lambda cfg: 0)
    monkeypatch.setattr(cli, "get_config", lambda: Config({"liteLLM": {"model": "m"}}))
    run_main(monkeypatch, tmp_path, "--jsonl")
    run_main(monkeypatch, tmp_path, "--version")
    assert seen == [True, False]


def test_jsonl_dispatch(monkeypatch, tmp_path):
    seen = []
    cfg = Config({"liteLLM": {"model": "yaml-model"}})
    monkeypatch.setattr(cli, "get_config", lambda: cfg)
    monkeypatch.setattr("ai_runtime_rex.core.cli.run_jsonl", lambda c: seen.append(c) or 0)
    code, out, err = run_main(monkeypatch, tmp_path, "--jsonl", "-m", "x", "--unsafe-local-tools")
    assert (code, out, err) == (0, "", "")
    assert seen == [cfg]
    check("jsonl_config", {k: cfg.get(k) for k in ("liteLLM.model", "cli.json", "cli.no_stream", "cli.verbose",
                                                    "cli.quiet", "cli.unsafe_local_tools",
                                                    "permissions.allow_buffer_size", "permissions.persist")})


def test_acp_flag_dispatch(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "get_config", lambda: Config({}))
    monkeypatch.setattr("ai_runtime_rex.core.acp.run_acp", lambda c, **kw: seen.append(kw) or 5)
    code, out, err = run_main(monkeypatch, tmp_path, "--acp", "-m", "mm", "--local-tools")
    assert (code, out, err) == (5, "", "")
    assert seen == [{"model": "mm", "local_tools": True, "config_path": None, "env_file": None}]


def _capture_oneshot(monkeypatch):
    seen = []

    def fake(config, opts, llm_factory=None):
        seen.append((config, opts, llm_factory))
        return 0
    monkeypatch.setattr("runtime.oneshot.run_oneshot", fake)
    return seen


ONESHOT_ARGV = [
    ["-i", "hello"],
    ["-f", "in.txt", "-o", "o.txt", "--append", "--system", "S", "--json", "--no-stream", "--max-tokens", "9",
     "--temperature", "0.1", "--no-tools", "-q", "--log-file", "l", "--log-format", "json", "--session", "s",
     "--continue"],
    ["-i", "x", "-vv", "--non-interactive"],
    [],  # stdin is not a terminal -> one-shot
]


@pytest.mark.parametrize("argv", ONESHOT_ARGV, ids=[" ".join(a) or "(stdin)" for a in ONESHOT_ARGV])
def test_oneshot_options(monkeypatch, tmp_path, argv):
    seen = _capture_oneshot(monkeypatch)
    code, out, err = run_main(monkeypatch, tmp_path, *argv)
    assert code == 0, err
    config, opts, factory = seen[0]
    assert callable(factory)
    check("oneshot " + json.dumps(argv), {"opts": dataclasses.asdict(opts), "err": err, "out": out,
                                          "model": config.get("liteLLM.model"),
                                          "max_tokens": config.get("liteLLM.max_tokens"),
                                          "local": config.get("cli.unsafe_local_tools")})


def test_oneshot_asker_on_a_terminal(monkeypatch, tmp_path):
    seen = _capture_oneshot(monkeypatch)
    run_main(monkeypatch, tmp_path, "-i", "x", stdin=_TTY(""), stderr=_TTY())
    assert isinstance(seen[0][1].asker, cli.TerminalAsker)
    run_main(monkeypatch, tmp_path, "-i", "x", "--non-interactive", stdin=_TTY(""), stderr=_TTY())
    assert seen[1][1].asker is None


def test_oneshot_with_fake_llm(monkeypatch, tmp_path):
    llm = FakeLLM("fake answer")
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm", lambda config: llm)
    code, out, err = run_main(monkeypatch, tmp_path, "-i", "hi", "--no-tools")
    assert (code, out) == (0, "fake answer\n"), err
    code, out, err = run_main(monkeypatch, tmp_path, "-i", "hi", "--no-tools", "--json", "-m", "jm")
    assert code == 0, err
    data = json.loads(out)
    check("oneshot_json_keys", sorted(data))
    assert data["response"] == "fake answer" if "response" in data else True


def test_prompt_runs_chat_with_fake_llm(monkeypatch, tmp_path):
    llm = FakeLLM("chat answer")
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm", lambda config: llm)
    monkeypatch.setattr(cli, "_ASKER", "sentinel")
    code, out, err = run_main(monkeypatch, tmp_path, "--json", "-m", "pm", "hello", "there")
    assert code == 0, err
    data = json.loads(out)
    assert cli._ASKER is None  # one_shot_asker(): stdin is not a terminal
    check("prompt_json", {k: v for k, v in data.items() if k != "context"})
    assert cli._REPL_LOOP is not None and cli._REPL_LOOP.llm is llm


def test_prompt_shell_line(monkeypatch, tmp_path):
    seen = []
    result = types.SimpleNamespace(ok=True, command="echo hi", stdout="hi\n", stderr="", exit_code=4)
    monkeypatch.setattr(cli, "run_shell", lambda cmd, timeout, config: seen.append((cmd, timeout)) or result)
    code, out, err = run_main(monkeypatch, tmp_path, "--json", "!echo hi")
    assert code == 4
    check("prompt_shell_json", [out, err, [str(s) for s in seen[0]]])
    monkeypatch.setattr(cli, "print_shell_result", lambda r: print("PRINTED", r.command))
    code, out, err = run_main(monkeypatch, tmp_path, "!echo hi")
    assert (code, out) == (4, "PRINTED echo hi\n")


def test_no_prompt_on_a_terminal_starts_the_repl(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(cli, "run_interactive", lambda reg, cfg, tool_note=None, **kw: seen.append((reg, tool_note)) or 9)
    monkeypatch.setattr("shutil.which", lambda name: None)
    code, out, err = run_main(monkeypatch, tmp_path, stdin=_TTY(""))
    assert code == 9
    registry, note = seen[0]
    check("repl_start", {"note": note, "commands": registry.list_commands(), "out": out, "err": err})


def test_unsafe_local_tools_warning(monkeypatch, tmp_path):
    _capture_oneshot(monkeypatch)
    code, out, err = run_main(monkeypatch, tmp_path, "-i", "x", "--unsafe-local-tools")
    assert err == "WARNING: --unsafe-local-tools enabled. Tools run on host without Docker guard.\n"


def test_allow_buffer_list(monkeypatch, tmp_path):
    code, out, err = run_main(monkeypatch, tmp_path, "--allow-buffer", "0", "--allow-buffer-list")
    check("allow_buffer_list_off", [code, out, err])
    code, out, err = run_main(monkeypatch, tmp_path, "--allow-buffer-list")
    assert code == 0
    check("allow_buffer_list_empty", [code, out.splitlines()[:1], err])


# --- --show-config -------------------------------------------------------------------------------------------

def test_show_config_rex_config(monkeypatch, tmp_path):
    path = _write_config(tmp_path)
    monkeypatch.setenv("AI_REX_TIMEOUT", "33")
    check("show_config_file", run_main(monkeypatch, tmp_path, "--config", str(path), "--show-config"))
    check("show_config_paid", run_main(monkeypatch, tmp_path, "--config", str(path), "--backend", "paid",
                                       "--show-config", "-m", "flag-model", "--max-tokens", "5"))
    monkeypatch.setenv("REX_CHAR_KEY", "sk-secret-never-shown")
    code, out, err = run_main(monkeypatch, tmp_path, "--config", str(path), "--backend", "paid", "--show-config")
    assert "sk-secret" not in out + err
    check("show_config_paid_key", [code, out, err])


def test_show_config_env_only(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_REX_MODEL", "env-model")
    monkeypatch.setenv("AI_REX_BASE_URL", "http://env.example:9/v1")
    monkeypatch.setenv("AI_REX_SHELL", "cmd")
    monkeypatch.setenv("AI_REX_ALLOW_BUFFER", "12")
    monkeypatch.setenv("AI_REX_AGENT__CONTEXT_WINDOW", "64000")
    monkeypatch.setenv("AI_REX_CONFIG", str(tmp_path / "missing.config"))
    check("show_config_env_missing_file", run_main(monkeypatch, tmp_path, "--show-config"))
    monkeypatch.setenv("AI_REX_CONFIG", str(_write_config(tmp_path, text="[tools]\nshell = auto\n")))
    check("show_config_env", run_main(monkeypatch, tmp_path, "--show-config"))


def test_show_config_yaml(monkeypatch, tmp_path):
    yaml = tmp_path / "c.yaml"
    yaml.write_text("liteLLM:\n  model: yaml-model\n  base_url: http://y:1/v1\n", encoding="utf-8")
    check("show_config_yaml", run_main(monkeypatch, tmp_path, "--config", str(yaml), "--show-config",
                                       "--shell", "bash"))


# --- error exits ---------------------------------------------------------------------------------------------

def test_error_exits(monkeypatch, tmp_path):
    rex = _write_config(tmp_path)
    yaml = tmp_path / "c.yaml"
    yaml.write_text("liteLLM:\n  model: y\n", encoding="utf-8")
    (tmp_path / "e.env").write_text("", encoding="utf-8")
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    cases = {
        "cwd": ["--cwd", str(tmp_path / "missing-dir"), "-i", "x"],
        "rex+envfile": ["--config", str(rex), "--env-file", str(tmp_path / "e.env"), "-i", "x"],
        "yaml+backend": ["--config", str(yaml), "--backend", "b", "-i", "x"],
        "envfile+backend": ["--env-file", str(tmp_path / "e.env"), "--backend", "b", "-i", "x"],
        "jsonl+backend": ["--jsonl", "--backend", "b"],
        "unknown backend": ["--config", str(rex), "--backend", "nope", "-i", "x"],
        "missing key env": ["--api-key-env", "REX_CHAR_KEY", "-i", "x"],
        "bad base url": ["--base-url", "ftp://x", "-i", "x"],
        "allow buffer": ["--allow-buffer", "-5", "-i", "x"],
        "allow buffer env": ["-i", "x"],
        "mcp": ["--mcp-config", str(tmp_path / "bad.json"), "-i", "x"],
        "mcp inline": ["--mcp", "noequals", "-i", "x"],
    }
    seen = _capture_oneshot(monkeypatch)
    results = {}
    for name, argv in cases.items():
        if name == "allow buffer env":
            monkeypatch.setenv("AI_REX_ALLOW_BUFFER", "lots")
        results[name] = list(run_main(monkeypatch, tmp_path, *argv))
        if name == "cwd":  # the OS error text differs per platform
            assert results[name][2].startswith("ai-rex: cannot use --cwd: ")
            results[name][2] = "ai-rex: cannot use --cwd: <os error>"
        monkeypatch.delenv("AI_REX_ALLOW_BUFFER", raising=False)
        monkeypatch.chdir(tmp_path)
    check("error_exits", results)
    check("error_exits_reached_oneshot", len(seen))


def test_cwd_flag_changes_directory(monkeypatch, tmp_path):
    seen = _capture_oneshot(monkeypatch)
    (tmp_path / "w").mkdir()
    code, _, err = run_main(monkeypatch, tmp_path, "--cwd", str(tmp_path / "w"), "-i", "x")
    assert code == 0, err
    assert Path.cwd() == tmp_path / "w" and seen


# --- REPL slash commands -------------------------------------------------------------------------------------

class _FakeLoop:
    def __init__(self):
        self.llm = types.SimpleNamespace(default_model="old")
        self.calls = []
        self.tools = {}
        self._mcp_manager = None

    def reset_context(self):
        self.calls.append("reset")

    def report_context(self):
        return {"percent": 12, "limit": 128_000, "source": "table"}

    def context_usage(self):
        return {"used": 500, "window": 1000, "messages": 3, "overhead": 100, "threshold": 900, "turn": 2}

    def interrupt(self):
        self.calls.append("interrupt")


def _registry(config):
    registry = cli.CommandRegistry()
    cli.register_core_commands(registry, config)
    return registry


def _exec(monkeypatch, registry, name, args):
    out, old = io.StringIO(), sys.stdout
    sys.stdout = out
    try:
        code = registry.execute(name, args)
    except SystemExit as exc:
        code = f"exit {exc.code}"
    finally:
        sys.stdout = old
    return [code, out.getvalue()]


SLASH = [
    ("help", {}), ("help", {"_0": "model"}), ("help", {"_0": "nope"}),
    ("timeout", {}), ("timeout", {"_0": "abc"}), ("timeout", {"_0": "-1"}), ("timeout", {"_0": "inf"}),
    ("timeout", {"_0": "90"}), ("timeout", {}),
    ("config", {"_0": "show", "_1": "liteLLM.model"}), ("config", {"show": "liteLLM.api_key"}),
    ("config", {"_0": "show"}), ("config", {"_0": "set", "a.b": 3}), ("config", {"_0": "set"}),
    ("config", {"_0": "bogus"}), ("config", {"_0": "show", "_1": "a.b"}),
    ("model", {}), ("model", {"_0": "new-model"}), ("model", {}),
    ("verbose", {}), ("verbose", {}), ("verbose", {"_0": "on"}), ("verbose", {"_0": "off"}),
    ("local", {"_0": "yes"}), ("local", {"_0": "0"}), ("local", {}),
    ("reset", {}), ("context", {}), ("mcp", {}), ("shell", {}), ("chat", {}), ("session", {}),
    ("allow", {}), ("exit", {}), ("quit", {}), ("q", {}),
]


def test_slash_commands_without_a_loop(monkeypatch):
    config = Config({"liteLLM": {"model": "m1", "api_key": "sk-hidden-123456", "base_url": "http://g:1"}})
    registry = _registry(config)
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm", lambda config: FakeLLM())
    results = [[name, args, *_exec(monkeypatch, registry, name, args)] for name, args in SLASH]
    check("slash_no_loop", results)
    check("slash_config_after", config.to_safe_dict())


def test_slash_commands_with_a_loop(monkeypatch):
    config = Config({"liteLLM": {"model": "m1", "base_url": "http://g:1"}, "tools": {"shell": "bash"}})
    registry = _registry(config)
    loop = _FakeLoop()
    monkeypatch.setattr(cli, "_REPL_LOOP", loop)
    monkeypatch.setattr("ai_runtime_rex.core.tools.bash.config_shell", lambda cfg: None)
    monkeypatch.setattr("ai_runtime_rex.core.tools.bash.shell_choice", lambda cfg: "bash")
    llm = FakeLLM()
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm", lambda config: llm)
    results = [[name, args, *_exec(monkeypatch, registry, name, args)]
               for name, args in [("model", {"_0": "m2"}), ("reset", {}), ("context", {}),
                                  ("timeout", {"_0": "7"})]]
    check("slash_with_loop", results)
    assert loop.llm is llm and loop.calls == ["reset"]


def test_slash_config_dump_masks_keys(monkeypatch):
    config = Config({"liteLLM": {"model": "m1", "api_key": "sk-hidden-123456"}})
    code, out = _exec(monkeypatch, _registry(config), "config", {})
    assert code == 0 and "sk-hidden-123456" not in out and out.startswith("Current configuration:\n")


def test_chat_command_passes_state_to_the_loop(monkeypatch):
    seen = {}

    def fake_create(config, **kw):
        seen.update(kw)
        loop = types.SimpleNamespace(instruction_paths=["AGENTS.md"], run=lambda p: "answer " + p)
        return loop
    monkeypatch.setattr("ai_runtime_rex.core.agent.create_agent_loop", fake_create)
    monkeypatch.setattr("ai_runtime_rex.runtime.providers.make_llm", lambda config: "LLM")
    monkeypatch.setattr(cli, "_ASKER", "ASKER")
    config = Config({"liteLLM": {"model": "m1"}, "cli": {"json": True}})
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    code, out = _exec(monkeypatch, _registry(config), "chat", {"prompt": "p"})
    assert code == 0
    assert seen["asker"] == "ASKER" and seen["llm_client"] == "LLM"
    assert json.loads(out) == {"ok": True, "model": "m1", "response": "answer p", "events": []}
    assert err.getvalue() == "instructions: AGENTS.md\n"
    assert cli._REPL_LOOP.on_context is not None


@pytest.mark.parametrize("as_json", [True, False])
@pytest.mark.parametrize("exc", [KeyboardInterrupt(), RuntimeError("boom"), TimeoutError("timed out")])
def test_chat_command_errors(monkeypatch, as_json, exc):
    def run(prompt):
        raise exc
    loop = types.SimpleNamespace(run=run)
    monkeypatch.setattr(cli, "_REPL_LOOP", loop)
    config = Config({"liteLLM": {"model": "m1", "timeout": 30}, "cli": {"json": as_json}})
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    code, out = _exec(monkeypatch, _registry(config), "chat", {"prompt": "p"})
    check(f"chat_error {as_json} {exc!r}", [code, out, err.getvalue()])


@pytest.mark.parametrize("answer,no_stream", [("text", False), ("text", True), ("", False), ("", True)])
def test_chat_command_plain_output(monkeypatch, answer, no_stream):
    loop = types.SimpleNamespace(run=lambda p: answer)
    monkeypatch.setattr(cli, "_REPL_LOOP", loop)
    config = Config({"liteLLM": {"model": "m1"}, "cli": {"no_stream": no_stream}})
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    code, out = _exec(monkeypatch, _registry(config), "chat", {"_0": "p"})
    check(f"chat_plain {answer!r} {no_stream}", [code, out, err.getvalue()])


def test_mcp_status_lines():
    config = Config({"mcp": {"servers": {"a": {"command": "x"}, "b": {"enabled": False}, "c": {}}}})
    check("mcp_lines_not_started", cli.mcp_status_lines(config, None))
    check("mcp_lines_none", cli.mcp_status_lines(Config({}), None))
    tool = types.SimpleNamespace(server="a", name="a__read", read_only=True, description="Reads\nmore")
    loop = types.SimpleNamespace(tools={"a__read": tool},
                                 _mcp_manager=types.SimpleNamespace(get_client=lambda n: object() if n == "a" else None))
    check("mcp_lines_connected", cli.mcp_status_lines(config, loop))


def test_step_error_message():
    config = Config({"liteLLM": {"timeout": 45}})
    check("step_errors", [cli.step_error_message(RuntimeError("boom"), config),
                          cli.step_error_message(TimeoutError(), config),
                          cli.step_error_message(ValueError("read timed out"), Config({})),
                          cli.EMPTY_TURN_NOTE, cli.LAUNCH_HINT])


# --- REPL line loop ------------------------------------------------------------------------------------------

class _Interface:
    def __init__(self, lines):
        self.lines = list(lines)

    def read(self, prompt):
        if not self.lines:
            raise EOFError
        item = self.lines.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


class _Recorder:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def execute(self, name, args):
        self.calls.append([name, args])
        key = args.get("prompt") or name
        if key in self.fail:
            raise self.fail[key]
        return 0


def test_repl_loop_routes_lines(monkeypatch):
    from ai_runtime_rex.core.cli import ansi
    shells = []
    monkeypatch.setattr(cli, "run_shell", lambda cmd, timeout, config: shells.append(str(cmd)) or "R")
    monkeypatch.setattr(cli, "print_shell_result", lambda r: print("SHELL", r))
    allows = []
    monkeypatch.setattr(cli, "run_allow_command", lambda cfg, text: allows.append(text) or 0)
    monkeypatch.setattr(ansi, "_enabled", False, raising=False)
    restores = []
    lines = ["", "   ", KeyboardInterrupt(), "/say hello", "/say", "--timeout 600", " --timeout 600",
             "!echo hi", "/allow remove C:\\a\\b", "/help model", "/model  x  y=1", "plain text",
             "/boom", "interrupted", "failing"]
    rec = _Recorder(fail={"boom": RuntimeError("bad"), "interrupted": KeyboardInterrupt(),
                          "failing": ValueError("nope")})
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = cli._repl_loop(_Interface(lines), rec, Config({}), ansi, lambda: restores.append(1))
    assert code == 0
    check("repl_loop", {"calls": rec.calls, "shells": shells, "allows": allows, "restores": len(restores),
                        "out": out.getvalue()})


def test_repl_loop_errors_in_shell_and_allow(monkeypatch):
    from ai_runtime_rex.core.cli import ansi

    def boom(*a, **k):
        raise OSError("no shell")
    monkeypatch.setattr(cli, "run_shell", boom)
    monkeypatch.setattr(cli, "run_allow_command", boom)
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    cli._repl_loop(_Interface(["!x", "/allow list", "/say z"]), _Recorder(fail={"z": RuntimeError("zz")}),
                   Config({}), ansi, lambda: None)
    text = out.getvalue()
    assert text.count("no shell") == 2 and "zz" in text


def test_run_interactive_sets_asker_and_restores_tty(monkeypatch, tmp_path):
    import atexit
    restored = []
    monkeypatch.setattr("ai_runtime_rex.core.cli.tty.snapshot", lambda: (lambda: restored.append(1)))
    registered = []
    monkeypatch.setattr(atexit, "register", registered.append)
    monkeypatch.setattr("ai_runtime_rex.core.config.paths.state_home", lambda: tmp_path / "state")
    monkeypatch.setattr(cli, "shell_banner", lambda cfg: "shell: X")
    monkeypatch.setattr(cli, "ReadlineInterface", lambda history, completer=None: _Interface([]))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    code = cli.run_interactive(_Recorder(), Config({"liteLLM": {"model": "m", "base_url": "u"}}), tool_note="NOTE")
    assert code == 0
    assert isinstance(cli._ASKER, cli.TerminalAsker)
    assert len(registered) == 1 and len(restored) >= 2  # once per loop turn and once in finally
    assert (tmp_path / "state").is_dir()
    text = out.getvalue()
    assert "model=m  endpoint=u" in text and "NOTE" in text and "shell: X" in text


# --- module state reaches the readers ------------------------------------------------------------------------

def test_state_on_the_module_reaches_readers(monkeypatch):
    loop = _FakeLoop()
    loop.gate = types.SimpleNamespace(rules=types.SimpleNamespace(buffer="BUF"))
    monkeypatch.setattr(cli, "_REPL_LOOP", loop)
    assert cli.current_allow_buffer(Config({})) == "BUF"
    cli._interrupt_repl_loop()
    assert loop.calls == ["interrupt"]
    monkeypatch.setattr(cli, "_MODEL_CACHE", ["alpha", "beta"])
    registry = cli.CommandRegistry()
    monkeypatch.setitem(sys.modules, "readline", types.SimpleNamespace(get_line_buffer=lambda: "/model a"))
    assert cli.completer("a", 0, registry, Config({})) == "alpha"
    assert cli.completer("a", 1, registry, Config({})) is None


def test_context_state_on_the_module(monkeypatch):
    err = io.StringIO()
    monkeypatch.setattr(sys, "stderr", err)
    cli._DEFAULT_WINDOW_HINTED.discard("mx")
    cli._CONTEXT_WHERE.clear()
    cli._CONTEXT_WHERE.update({"how": "SET IT HERE"})
    notice = "Context size of model mx is unknown (default 32k); SET IT HERE, or set the environment variable " \
        f"{cli.CONTEXT_ENV}=<tokens>."
    cli._on_context({"model": "mx", "source": "default", "limit": 32000, "percent": 91, "warning": True,
                     "notice": notice})
    assert cli._LAST_CONTEXT["model"] == "mx"
    check("on_context", err.getvalue())
    cli._CONTEXT_WHERE.clear()


def test_main_fills_context_where(monkeypatch, tmp_path):
    _capture_oneshot(monkeypatch)
    path = _write_config(tmp_path)
    run_main(monkeypatch, tmp_path, "--config", str(path), "-i", "x")
    check("context_where_main", _norm(dict(cli._CONTEXT_WHERE)["how"], tmp_path))


def test_broken_pipe_exit_code_and_quiet(monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "_main", lambda: (_ for _ in ()).throw(BrokenPipeError()))
    monkeypatch.setattr(cli, "quiet_broken_pipe", lambda stream=None: calls.append(stream))
    assert cli.main() == 141 and calls == [None]
