# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""The ``claude`` CLI as a process: the tool-less command line, the one startup flag probe and the runner."""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .errors import GatewayError, one_line


def _load_procutil() -> Any:
    """Load procutil.py by path (stdlib only; avoids importing the whole runtime package).

    In the repo it is ai_runtime_rex/core/procutil.py; a portable install (kiko) puts it in
    runtimelib/procutil.py next to scripts/.
    """
    root = Path(__file__).resolve().parents[2]  # scripts/cgw/process.py -> the folder that holds scripts/
    candidates = (root / "ai_runtime_rex" / "core" / "procutil.py", root / "runtimelib" / "procutil.py")
    path = next((c for c in candidates if c.is_file()), candidates[0])
    spec = importlib.util.spec_from_file_location("_gateway_procutil", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_procutil = _load_procutil()
kill_tree = _procutil.kill_tree
safe_which = _procutil.safe_which
popen_group_kwargs = _procutil.popen_group_kwargs

_FLAG_RE = re.compile(rb"--[a-z][a-z0-9-]*")
_COMMAND_OPTIONS = frozenset({"json_schema", "dont_ask", "no_slash"})


def build_command(claude_bin: str | list[str], model: str, setting_sources: bool = False,
                  safe_mode: bool = False, system_prompt: str | None = None, **options: Any) -> list[str]:
    """Argument list for one non-interactive, tool-less Claude call.

    Built-in tools are always off (`--tools ""`, `--strict-mcp-config`, never `--mcp-config`).
    Options: ``dont_ask`` adds `--permission-mode dontAsk` (anything not pre-approved is denied; nothing
    is pre-approved) and ``no_slash`` adds `--disable-slash-commands` (no skills); both are passed
    when the startup probe lists the flag. Checked live with CLI 2.1.332: the session's init event
    then reports tools [], mcp_servers [], skills [] and permissionMode dontAsk.

    ``safe_mode`` (`--safe-mode`) disables all customizations, including the
    user's global CLAUDE.md, memory, hooks and settings, while keeping the
    login. Without it, ``setting_sources`` loads only the user's own settings,
    never project or local ones (the user's CLAUDE.md still loads then).
    Tool mode may add a short constant ``system_prompt`` and the fixed envelope
    ``json_schema`` option; `--tools ""` stays and `--mcp-config` is never passed.
    ``claude_bin`` may be a list (tests launch a fake as [python, fake.py]).
    """
    unknown = sorted(set(options) - _COMMAND_OPTIONS)
    if unknown:
        raise TypeError(f"build_command() got an unexpected keyword argument '{unknown[0]}'")
    prefix = list(claude_bin) if isinstance(claude_bin, (list, tuple)) else [claude_bin]
    cmd = prefix + [
        "-p",
        "--model", model,
        "--output-format", "json",
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    if safe_mode:
        cmd.append("--safe-mode")
    elif setting_sources:
        cmd += ["--setting-sources", "user"]
    if system_prompt:
        cmd += ["--system-prompt", system_prompt]
    if options.get("dont_ask"):
        cmd += ["--permission-mode", "dontAsk"]
    if options.get("no_slash"):
        cmd.append("--disable-slash-commands")
    if options.get("json_schema") is not None:
        cmd += ["--json-schema", json.dumps(options["json_schema"], separators=(",", ":"))]
    return cmd


def cli_flags(claude_bin: str) -> set[str] | None:
    """Option names listed by `claude --help`, or None when the probe fails (retried once).

    A non-zero exit or an output without any option name counts as a failed probe.

    Called once at startup; requests never probe again.
    """
    for _ in range(2):
        try:
            proc = subprocess.run([claude_bin, "--help"], capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if proc.returncode != 0:
            continue
        out = proc.stdout or b""
        if isinstance(out, str):
            out = out.encode("utf-8", errors="replace")
        found = {m.decode("ascii") for m in _FLAG_RE.findall(out)}
        if found:  # an empty set means the output was not a help text: treat as a failed probe
            return found
    return None


def run_claude(prompt: str, model: str, claude_bin: str | list[str], timeout: float,
               flags: Any = frozenset(), system_prompt: str | None = None,
               json_schema: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run the CLI with the prompt on stdin; return {'text', 'usage'} (+ 'structured').

    ``flags`` is the startup probe result (see cli_flags); nothing is probed here.
    With ``json_schema`` the CLI's ``structured_output`` object is returned as 'structured'.
    The CLI runs in a fresh private directory (mode 0700 on POSIX) that is
    removed after the call, so it never sees another request's files. On a
    timeout the whole process tree is killed.
    """
    flags = flags or frozenset()
    cmd = build_command(claude_bin, model, "--setting-sources" in flags, "--safe-mode" in flags,
                        system_prompt, json_schema=json_schema, dont_ask="--permission-mode" in flags,
                        no_slash="--disable-slash-commands" in flags)
    workdir = tempfile.mkdtemp(prefix="claude-gw-")
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=workdir,
            **popen_group_kwargs(),
        )
        try:
            out, err = proc.communicate(input=prompt.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            try:
                proc.communicate(timeout=5)
            except (subprocess.TimeoutExpired, OSError, ValueError):
                pass
            raise GatewayError(504, f"claude CLI timed out after {timeout:.0f}s", "timeout")
    except OSError as exc:
        raise GatewayError(502, f"cannot start claude CLI: {exc.__class__.__name__}", "cli_unavailable")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return _cli_result(proc.returncode, out, err, json_schema is not None)


def _cli_result(code: int, out: bytes, err: bytes | None, structured: bool) -> dict[str, Any]:
    """The CLI's JSON result as {'text', 'usage'} (+ 'structured'); GatewayError 502 for a failed call."""
    stdout = out.decode("utf-8", errors="replace").strip()
    try:
        data = json.loads(stdout) if stdout else None
    except (ValueError, RecursionError):  # bad or absurdly nested JSON -> 502 below
        data = None
    stderr_line = one_line((err or b"").decode("utf-8", errors="replace"))
    if not isinstance(data, dict):
        why = f": {stderr_line}" if stderr_line else ""
        raise GatewayError(502, f"claude CLI failed (exit {code}, no JSON result){why}", "cli_error",
                           f"exit={code} stderr={stderr_line or '-'}")
    if data.get("is_error") or code != 0:
        # The CLI puts its reason (e.g. "Not logged in") in `result`; stderr is the fallback.
        detail = one_line(data.get("result"), 300) or stderr_line or str(data.get("subtype") or "unknown error")
        raise GatewayError(502, f"claude CLI error (exit {code}): {detail}", "cli_error",
                           f"exit={code} reason={detail[:160]}")
    usage = data.get("usage") or {}
    result = {"text": str(data.get("result") or ""), "usage": usage}
    if structured and isinstance(data.get("structured_output"), dict):
        result["structured"] = data["structured_output"]
    return result
