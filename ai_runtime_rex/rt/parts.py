# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
# Licensed under MIT License
"""The rex parts of ``rex rt``: banner, gateway file, tools, permission rules. The prompt itself is ``rexlib.cli``.

- ``config_path()``: ``AI_REX_GATEWAY`` (a path) > ``<install folder>/gateway.toml`` > the built-in (``gateway-key.toml`` instead when ``KIKO_API_KEY`` is set)
  ``gateway.toml`` beside this file (kiko on 127.0.0.1:4000). Like ``rex.config``, never the home folder or the
  current directory.
- ``default_tools()``: the rex tools in local mode (no Docker guard): fileops, edit, bash, git, webfetch,
  websearch. The permission question is the boundary, as in ai-rex without Docker.
- ``options()``: the rex permission rules (``PermissionRules`` in local mode: reads allowed, every write or
  command asks, network asks) and webfetch/websearch as outward tools (always ask, no "always").
- ``banner(config)``: the ai-rex start banner (``>> rex 0.4.0 . sonnet via kiko`` and the workspace line).
"""

from __future__ import annotations

import os
import sys
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from rexlib import GatewayConfig, Tool, ToolCall, ToolPolicy
from rexlib.cli import CliOptions, paste_input
from rexlib.gateway import PRESETS

GATEWAY_ENV = "AI_REX_GATEWAY"
BUILT_IN = Path(__file__).with_name("gateway.toml")
BUILT_IN_KEYED = Path(__file__).with_name("gateway-key.toml")  # the same, every model with key_env = KIKO_API_KEY
KIKO_KEY_ENV = "KIKO_API_KEY"
OUTWARD = frozenset({"webfetch", "websearch"})
TOOLS_LINE = ("tools: LOCAL on this machine, no Docker guard in this prompt (docker_guard.* is not used) - "
              "reads allowed, every write or command asks first")
SYSTEM = ("You are rex, a coding assistant in a terminal. The workspace is {cwd} on {os}. Read files with the tools "
          "before you answer questions about them; keep answers short and plain.")


def config_path(environ: Any = None, install: Path | None = None) -> Path:
    """The gateway file ``rex rt`` reads (see the module docstring)."""
    env = os.environ if environ is None else environ
    if env.get(GATEWAY_ENV):
        return Path(env[GATEWAY_ENV]).expanduser()
    if install is None:
        from ai_runtime_rex.core.permissions.allow_buffer import install_dir
        install = install_dir()
    if install is not None and (install / "gateway.toml").is_file():
        return install / "gateway.toml"
    # kiko with auth on needs a key; with it off, a model whose key variable is unset would be skipped
    return BUILT_IN_KEYED if (env.get(KIKO_KEY_ENV) or "").strip() else BUILT_IN


def default_tools() -> list[Tool]:
    """The rex tools, running on this machine (``cli.unsafe_local_tools``) behind the permission question."""
    from ai_runtime_rex.core.config import Config
    from ai_runtime_rex.core.tools import BashTool, FileOpsTool, GitTool, WebSearchTool
    from ai_runtime_rex.core.tools.edit import EditTool
    from ai_runtime_rex.core.tools.webfetch import WebFetchTool

    config = Config({"cli": {"unsafe_local_tools": True}})
    return [FileOpsTool(config), EditTool(config), BashTool(config), GitTool(config), WebFetchTool(),
            WebSearchTool(config)]


def rex_policy(workspace: Path) -> ToolPolicy:
    """The ai-rex rules in local mode, kept in memory (an "always" answer lasts for the session)."""
    from ai_runtime_rex.core.permissions.rules import MODE_LOCAL, PermissionRules

    rules = PermissionRules(None, workspace, persist=False)

    def decide(call: ToolCall, args: dict[str, Any]) -> tuple[str, str]:
        verdict = rules.evaluate(str(call.function.get("name") or ""), args, MODE_LOCAL)
        return verdict.decision.value, verdict.reason

    return ToolPolicy(decide=decide)


def _vt_terminal() -> bool:
    """Bracketed paste and cursor codes are safe: not a legacy Windows console."""
    return os.name != "nt" or bool(os.environ.get("WT_SESSION") or os.environ.get("TERM"))


def options(workspace: Path | None = None) -> CliOptions:
    cwd = workspace or Path.cwd()
    return CliOptions(policy=rex_policy(cwd), outward=OUTWARD, system=SYSTEM.format(cwd=cwd, os=sys.platform),
                      prompt="rex> ", input_fn=partial(paste_input, vt=_vt_terminal()))  # a paste is one prompt


def banner(config: GatewayConfig, workspace: Path | None = None) -> str:
    """The ai-rex start banner for the first class's primary model, plus the tools line."""
    import ai_runtime_rex
    from rexlib.cli.console import clean  # names from the gateway file reach the terminal: no control characters
    from runtime.repl_helpers import needs_ascii, startup_banner

    classes = list(config.classes.values())
    first = classes[0].models[0] if classes and classes[0].models else next(iter(config.models), "")
    model = config.models.get(first)
    if model is None:
        return f"rex {ai_runtime_rex.__version__}: no models in the gateway file\n{TOOLS_LINE}"
    url = model.base_url or ""
    backend = next((name for name, p in PRESETS.items() if p.base_url == url), urlsplit(url).netloc or model.provider)
    head = startup_banner(ai_runtime_rex.__version__, clean(first), clean(backend), workspace or Path.cwd(),
                          ascii_only=needs_ascii(sys.stdout))
    return f"{head}\n{TOOLS_LINE}"
