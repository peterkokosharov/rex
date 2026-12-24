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
- ``rex_gate()``: the permission gate built from the config (user rules, hooks) like ``rex rt ARGS``; it also
  checks webfetch redirects (``default_tools(gate)``).
- ``options()``: the gate as the prompt's policy (local mode: reads allowed, every write or command asks, network
  asks, user deny/ask/allow rules and pre_tool hooks apply) and webfetch/websearch/bash as outward tools (always ask,
  no "always").
- ``banner(config)``: the ai-rex start banner (``>> rex 0.5.4 . sonnet via kiko`` and the workspace line).
"""

from __future__ import annotations

import copy
import os
import sys
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from rexlib import GatewayConfig, Tool, ToolCall, ToolPolicy
from rexlib.cli import CliOptions, paste_input
from rexlib.gateway import PRESETS

from ai_runtime_rex.appkit.backend import product_name

GATEWAY_ENV = "AI_REX_GATEWAY"
BUILT_IN = Path(__file__).with_name("gateway.toml")
BUILT_IN_KEYED = Path(__file__).with_name("gateway-key.toml")  # the same, every model with key_env = KIKO_API_KEY
KIKO_KEY_ENV = "KIKO_API_KEY"
OUTWARD = frozenset({"webfetch", "websearch", "bash"})  # bash: always asks, never "always" (SM step 14)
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
        from rex_tools.permissions.allow_buffer import install_dir
        install = install_dir()
    if install is not None and (install / "gateway.toml").is_file():
        return install / "gateway.toml"
    # kiko with auth on needs a key; with it off, a model whose key variable is unset would be skipped
    return BUILT_IN_KEYED if (env.get(KIKO_KEY_ENV) or "").strip() else BUILT_IN


class _AskProbe:
    """The gate's asker in ``rex rt``: the prompt (``rexlib.cli``) asks the user, so the gate only reports "ask"."""

    def ask(self, request: Any) -> str:  # NOSONAR S1172 - asker interface
        return "deny"


def rex_gate(workspace: Path | None = None, config: Any = None, skip: bool = False) -> Any:
    """The permission gate of ``rex rt``, built from the config like ``rex rt ARGS`` builds it: the user's
    ``permissions`` (deny / ask / allow rules) and ``hooks`` sections, local mode, rules kept in memory (an
    "always" answer lasts for the session; the prompt remembers it). ``config`` None = the default config
    (``config.yaml``, ``.env``, ``AI_REX_*``)."""
    from ai_runtime_rex.core.agent.gate import PermissionGate
    from ai_runtime_rex.core.config import Config

    config = Config.load() if config is None else Config(copy.deepcopy(config._data), copy.deepcopy(config._yaml_data), config.sources)  # never mutate the caller's
    config.set("cli.unsafe_local_tools", True)  # the tools run on this machine (default_tools)
    if skip:  # --dangerously-skip-permissions: the tools here are always local; the flag wins
        config.set("cli.skip_permissions", True)
    return PermissionGate.from_config(config, asker=_AskProbe(), workspace=str(workspace or Path.cwd()),
                                      persist=False)


def default_tools(gate: Any = None) -> list[Tool]:
    """The rex tools, running on this machine (``cli.unsafe_local_tools``) behind the permission question. With a
    ``gate`` (``rex_gate()``) webfetch checks each redirect to another host against its rules."""
    from ai_runtime_rex.core.config import Config
    from rex_tools.bash import BashTool
    from rex_tools.fileops import FileOpsTool
    from rex_tools.git import GitTool
    from rex_tools.websearch import WebSearchTool
    from rex_tools.edit import EditTool
    from rex_tools.webfetch import WebFetchTool

    config = Config({"cli": {"unsafe_local_tools": True}})
    webfetch = WebFetchTool()
    if gate is not None:
        webfetch.redirect_check = gate.check_redirect
    return [FileOpsTool(config), EditTool(config), BashTool(config), GitTool(config), webfetch,
            WebSearchTool(config)]


def rex_policy(workspace: Path, gate: Any = None, tools: Any = None) -> ToolPolicy:
    """The ai-rex permission gate as a ``ToolPolicy``: the same user rules and hooks as ``rex rt ARGS``. A gate
    that allows, denies or asks becomes allow, deny or ask for the prompt."""
    gate = gate or rex_gate(workspace)
    by_name = {t.name: t for t in (tools or [])}

    def decide(call: ToolCall, args: dict[str, Any]) -> tuple[str, str]:
        try:
            name = str(call.function.get("name") or "")
            result = gate.check(name, args, by_name.get(name))
        except Exception:  # fail closed: a broken check is a deny
            return "deny", "internal check error"
        if result.allowed:
            return "allow", ""
        return ("ask", "") if result.source == "user" else ("deny", result.reason)  # the probe answers "user"

    return ToolPolicy(decide=decide)


def _vt_terminal() -> bool:
    """Bracketed paste and cursor codes are safe: not a legacy Windows console."""
    return os.name != "nt" or bool(os.environ.get("WT_SESSION") or os.environ.get("TERM"))


def first_base_url(config: GatewayConfig) -> str:
    """The base URL of the first class's primary model (the start target), or ''."""
    classes = list(config.classes.values())
    first = classes[0].models[0] if classes and classes[0].models else next(iter(config.models), "")
    model = config.models.get(first)
    return (model.base_url or "") if model is not None else ""


def options(workspace: Path | None = None, gate: Any = None, tools: Any = None, base_url: str = "") -> CliOptions:
    """The prompt options. With a ``base_url`` the prompt label follows the backend: ``ai-rex> `` with an external
    kiko, else ``rex> ``."""
    cwd = workspace or Path.cwd()
    name = product_name(base_url) if base_url else "rex"
    return CliOptions(policy=rex_policy(cwd, gate, tools), outward=OUTWARD,
                      system=SYSTEM.format(cwd=cwd, os=sys.platform), prompt=f"{name}> ", input_fn=partial(paste_input, vt=_vt_terminal()))  # a paste is one prompt


def banner(config: GatewayConfig, workspace: Path | None = None) -> str:
    """The ai-rex start banner for the first class's primary model, plus the tools line."""
    import ai_runtime_rex
    from rexlib.cli.console import clean  # names from the gateway file reach the terminal: no control characters
    from ai_runtime_rex.rt.banner import needs_ascii, startup_banner

    classes = list(config.classes.values())
    first = classes[0].models[0] if classes and classes[0].models else next(iter(config.models), "")
    model = config.models.get(first)
    if model is None:
        return f"rex {ai_runtime_rex.__version__}: no models in the gateway file\n{TOOLS_LINE}"
    url = model.base_url or ""
    backend = next((name for name, p in PRESETS.items() if p.base_url == url), urlsplit(url).netloc or model.provider)
    head = startup_banner(ai_runtime_rex.__version__, clean(first), clean(backend), workspace or Path.cwd(),
                          ascii_only=needs_ascii(sys.stdout))
    name = product_name(url)  # the same rule as the prompt label: ai-rex with an external kiko, else rex
    head = head.replace(f"rex {ai_runtime_rex.__version__}", f"{name} {ai_runtime_rex.__version__}", 1)
    return f"{head}\n{TOOLS_LINE}"
