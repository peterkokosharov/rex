# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Public-API snapshot (cleanup plan step 2): fails on an accidental rename or removal.

Covers the embedding facade (``ai_runtime_rex.api``), the ``ai-rex`` command-line flags and the ``rex.config``
section and key names. A deliberate change edits the snapshot in the same commit.
"""

from __future__ import annotations

import dataclasses
import inspect
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

AGENT_INIT = [
    ("model", None), ("port", None), ("base_url", None), ("api_key", None), ("provider", None), ("tools", None),
    ("asker", None), ("llm_client", None), ("config_overrides", None),
]
AGENT_METHODS = [
    "close", "context_usage", "interrupt", "list_models", "model", "reset", "run", "set_model", "status", "stream",
]  # TUI plan E4 (context_usage, set_model), E5 (status), Gate A (list_models): deliberate additions
AGENT_EVENT_FIELDS = ["kind", "text", "name", "args", "result", "data"]  # TUI plan E2: deliberate addition

CLI_FLAGS = {
    "-h", "--help", "--version", "--config", "--backend", "--show-config", "--env-file", "-m", "--model", "-i",
    "--input", "-f", "--input-file", "-o", "--output", "--append", "-p", "--port", "--base-url", "--provider",
    "--api-key-env", "--system", "--profile", "--context", "--max-tokens", "--temperature", "--timeout", "--no-tools",
    "--session", "--continue", "--non-interactive", "--cwd", "--workspace", "--stream", "--log-file",
    "--log-format", "--json", "--jsonl", "--acp", "--dangerously-skip-permissions", "--no-stream", "-v", "-q", "--mcp-config", "--mcp", "--no-mcp",
    "--mcp-allow", "--mcp-trust-readonly", "--shell", "--allow-buffer", "--allow-buffer-list",
    "--unsafe-local-tools", "--verbose", "--quiet", "--local-tools", "--ui-jsonl",
}

REX_CONFIG = {
    "FILE_NAME": "rex.config",
    "ENV_PATH": "AI_REX_CONFIG",
    "ENV_BACKEND": "AI_REX_BACKEND",
    "PROVIDERS": ("auto", "openai", "anthropic", "gemini"),
    "SHELLS": ("auto", "bash", "powershell", "cmd"),
    "BACKEND_KEYS": ("provider", "base_url", "model", "api_key_env", "timeout", "max_tokens", "context_window"),
    "SECTION_KEYS": {"backend": ("default",), "tools": ("shell", "shell_path"),
                     "permissions": ("allow_buffer_size",),
                     "agent": ("max_steps", "tool_choice", "offer_tools"),  # step 13 + review fix: deliberate additions
                     "ui": ("language", "theme", "hide_unbuilt", "about_extra")},  # the [ui] section of every front-end
}


def test_api_exports():
    from ai_runtime_rex import api

    assert api.__all__ == ["Agent", "AgentEvent"]


def test_agent_signature():
    from ai_runtime_rex.api import Agent

    params = list(inspect.signature(Agent.__init__).parameters.values())[1:]
    assert [(p.name, p.default) for p in params] == AGENT_INIT
    assert all(p.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD for p in params)
    assert str(inspect.signature(Agent.stream)) == "(self, text: 'str', events: 'bool' = False) -> 'Iterator[Any]'"
    assert str(inspect.signature(Agent.run)) == "(self, text: 'str') -> 'str'"
    assert [n for n in dir(Agent) if not n.startswith("_")] == AGENT_METHODS
    assert hasattr(Agent, "__enter__") and hasattr(Agent, "__exit__")


def test_agent_event_fields():
    from ai_runtime_rex.api import AgentEvent

    assert [f.name for f in dataclasses.fields(AgentEvent)] == AGENT_EVENT_FIELDS


def _cli_flags() -> set[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT)
    env["COLUMNS"] = "200"
    for key in [k for k in env if k.startswith(("RUNTIME_", "AI_REX_"))]:
        env.pop(key)
    result = subprocess.run(
        [sys.executable, "-P", "-m", "runtime", "--help"], cwd=REPO_ROOT, env=env, stdin=subprocess.DEVNULL,
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stderr
    flags: set[str] = set()
    for line in result.stdout.splitlines():
        if line.startswith("  -"):  # option lines of the "options:" block; the text before the 2-space gap
            head = re.split(r"\s{2,}", line.strip())[0]
            flags.update(re.findall(r"(?<![\w-])(--?[A-Za-z][\w-]*)", head))
    return flags


def test_cli_flag_set():
    found = _cli_flags()
    assert found >= CLI_FLAGS, f"flags removed or renamed: {sorted(CLI_FLAGS - found)}"
    assert found <= CLI_FLAGS, f"flags added (update the snapshot on purpose): {sorted(found - CLI_FLAGS)}"


def test_rex_config_names():
    from ai_runtime_rex.runtime import rexconfig

    assert {name: getattr(rexconfig, name) for name in REX_CONFIG} == REX_CONFIG
