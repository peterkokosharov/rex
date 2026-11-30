# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Config assembly for ai-rex (moved out of ``runtime/__main__.py``, cleanup plan step 10).

Which config is read (rex.config / environment, an older YAML config, or the bridge modes' file config), how
the flags are applied on top of it, the shell, tool-mode, permission-store and allow-buffer choices, and the
``--show-config`` report. A usage error raises :class:`UsageError`; ``main()`` prints ``ai-rex: <message>``
and exits 2.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ai_runtime_rex.core import Config

# Config keys used in several places (Sonar S1192).
KEY_MODEL = "liteLLM.model"
KEY_BASE_URL = "liteLLM.base_url"
KEY_TIMEOUT = "liteLLM.timeout"
KEY_SHELL = "tools.shell"
KEY_SHELL_PATH = "tools.shell_path"
KEY_PERSIST = "permissions.persist"
KEY_LOCAL_TOOLS = "cli.unsafe_local_tools"
KEY_SHELL_TIMEOUT = "cli.shell_timeout"
KEY_ALLOW_BUFFER = "permissions.allow_buffer_size"
CONTEXT_ENV = "AI_REX_AGENT__CONTEXT_WINDOW"


class UsageError(Exception):
    """A wrong combination of flags or a bad value: ``main()`` prints ``ai-rex: <message>`` and returns 2."""


@dataclass
class LoadedConfig:
    """The config of this run and where its settings came from (for ``--show-config``)."""

    config: Any = None
    selection: Any = None  # rexconfig.Selection: the rex.config file and backend in use
    origins: dict[str, str] = field(default_factory=dict)
    legacy: Any = None  # the YAML --config path, else None


def load_config(args: Any, env_only: bool, fallback: Callable[[], Any]) -> LoadedConfig:
    """Read the config. Plain REPL / one-shot use flags, the environment and rex.config (runtime.rexconfig:
    --config PATH, AI_REX_CONFIG or <install>/rex.config; nothing is written, see runtime.envconfig). A YAML
    --config, --env-file and the bridge modes (--jsonl, --acp) without a rex.config --config keep the older
    file config (``fallback()``, normally ``get_config``)."""
    from ai_runtime_rex.runtime import rexconfig
    legacy = args.config if args.config and rexconfig.is_legacy(args.config) else None
    rex_flag = args.config if args.config and not legacy else None
    loaded = LoadedConfig(selection=rexconfig.Selection(), legacy=legacy)
    if rex_flag and args.env_file:
        raise UsageError("--env-file works only with a YAML --config, not with a rex.config")
    if legacy or args.env_file:
        if args.backend:
            raise UsageError("--backend needs a rex.config, not a YAML --config or --env-file")
        loaded.config = Config.load(legacy, args.env_file)
    elif env_only or rex_flag:
        loaded.selection, loaded.config = _env_config(args, rex_flag, loaded.origins)
    else:
        if args.backend:
            raise UsageError("--backend with --jsonl/--acp needs --config PATH/rex.config")
        loaded.config = fallback()
    return loaded


def _env_config(args: Any, rex_flag: Any, origins: dict[str, str]) -> tuple[Any, Any]:
    """(selection, config) from the flags, the environment and the rex.config file."""
    from ai_runtime_rex.runtime import rexconfig
    from ai_runtime_rex.runtime.envconfig import env_config
    try:
        selection = rexconfig.select(rex_flag, args.backend)
        config = env_config(model=args.model, port=args.port, base_url=args.base_url,
                            provider=args.provider, api_key_env=args.api_key_env, timeout=args.timeout,
                            file=selection.endpoint(), origins=origins, strict=not args.show_config)
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    return selection, config


def apply_endpoint_flags(loaded: LoadedConfig, args: Any, env_only: bool) -> None:
    """Model, endpoint, profile, answer limit, permission store and allow buffer from the flags."""
    config, origins = loaded.config, loaded.origins
    if args.model:
        config.set(KEY_MODEL, args.model)
        origins["model"] = "flag --model"
    if (args.port or args.base_url) and not env_only:
        config.set(KEY_BASE_URL, args.base_url or f"http://127.0.0.1:{args.port}")
    if args.profile:
        config.set("agent.profile", ",".join(args.profile))
    if args.max_tokens:
        config.set("liteLLM.max_tokens", args.max_tokens)  # the native adapters' output limit, also in the REPL
        origins["max_tokens"] = "flag --max-tokens"
    if env_only:
        apply_permission_store(config)
    apply_agent_policy(config, loaded.selection)
    try:
        origins["allow_buffer_size"] = apply_allow_buffer(config, args.allow_buffer, env_only=env_only,
                                                          file=loaded.selection.permission("allow_buffer_size"))
    except ValueError as exc:
        raise UsageError(str(exc)) from None


def apply_cli_flags(loaded: LoadedConfig, args: Any) -> None:
    """Output switches, MCP servers and the shell from the flags."""
    config = loaded.config
    config.set("cli.json", bool(args.json))
    config.set("cli.no_stream", bool(args.no_stream))
    config.set("cli.verbose", bool(args.verbose))
    config.set("cli.quiet", bool(args.quiet))
    from ai_runtime_rex.core.mcp.cliconfig import McpConfigError, apply as apply_mcp
    try:
        apply_mcp(config, args.mcp_config, args.mcp, args.no_mcp, args.mcp_allow,
                  warn=lambda m: print(m, file=sys.stderr),
                  trust_readonly=bool(getattr(args, "mcp_trust_readonly", False)))
    except McpConfigError as exc:
        raise UsageError(str(exc)) from None
    loaded.origins["shell"] = apply_shell_choice(config, args.shell, ShellSeams(rex=loaded.selection))


@dataclass
class ShellSeams:
    """Inputs of :func:`apply_shell_choice` besides the config and the flag; every field defaults to the real thing.

    ``environ``: the environment (``os.environ``); ``install``: the install folder (``"detect"`` = look it up);
    ``nt``: Windows or not (``os.name``); ``isfile``: file test (``os.path.isfile``); ``rex``: the rex.config
    selection (``rexconfig.Selection``, None = no rex.config); ``err``: stream for warnings (stderr).
    """
    environ: Any = None
    install: Any = "detect"
    nt: Optional[bool] = None
    isfile: Any = None
    rex: Any = None
    err: Any = None


def apply_shell_choice(config: Config, flag: Optional[str] = None, seams: Optional[ShellSeams] = None) -> str:
    """Shell for the bash tool and ! commands: ``--shell`` > ``AI_REX_SHELL`` > config ``tools.shell`` (e.g. env
    ``AI_REX_TOOLS__SHELL``) > rex.config ``[tools] shell`` / ``shell_path`` > (Windows) the shell recorded at
    install time in the older ``<install>/ai-rex.json`` > automatic detection. Returns where the choice came from."""
    seams = seams or ShellSeams()
    environ, install, nt, isfile, rex, err = (seams.environ, seams.install, seams.nt, seams.isfile, seams.rex,
                                              seams.err)
    env = os.environ if environ is None else environ
    if flag:
        config.set(KEY_SHELL, flag)
        return "flag --shell"
    if env.get("AI_REX_SHELL"):
        config.set(KEY_SHELL, env["AI_REX_SHELL"])
        return "env AI_REX_SHELL"
    if config.get(KEY_SHELL):
        return "env AI_REX_TOOLS__SHELL / config file"
    shell = rex.tool("shell") if rex is not None else None
    if shell is not None:
        config.set(KEY_SHELL, shell.value)
        path = rex.tool("shell_path")
        if path is not None and shell.value != "auto":
            if (isfile or os.path.isfile)(str(path.value)):
                config.set(KEY_SHELL_PATH, str(path.value))
            else:
                print(f"ai-rex: shell_path {path.value} ({path.where}) not found; using the {shell.value} found "
                      f"automatically (fix rex.config or run install.cmd)", file=err or sys.stderr)
        return f"file {shell.where}"
    if not ((os.name == "nt") if nt is None else nt):
        return "default (login shell)"  # Linux, macOS, BSD: auto = the login shell (SHELL) first
    from ai_runtime_rex.runtime.shellsetup import SETTINGS_NAME, apply_recorded_shell
    if install == "detect":
        from ai_runtime_rex.core.permissions.allow_buffer import install_dir
        install = install_dir()
    kwargs = {"isfile": isfile} if isfile is not None else {}
    if apply_recorded_shell(config, install, **kwargs):
        return f"recorded in {Path(install) / SETTINGS_NAME}"
    return "default (automatic detection)"


def apply_tool_mode(config: Config, flag: bool, env_only: bool, docker: Optional[bool] = None) -> Optional[str]:
    """Decide where tools run; returns a one-line note when the Docker-less fallback was taken.

    ``--local-tools`` -> local. A ``docker_guard.engine`` that is set but missing is a usage error (no silent local
    fallback). An explicit ``cli.unsafe_local_tools`` (env ``AI_REX_CLI__UNSAFE_LOCAL_TOOLS``) or
    ``permissions.mode`` is kept. Otherwise, in the env-only modes (plain REPL, one-shot) without a ``docker``
    command, tools run locally behind the permission gate: reads are allowed, every write or command asks
    (and is denied when nobody can answer). Without this fallback every tool call failed on the missing guard.
    """
    if flag:
        config.set(KEY_LOCAL_TOOLS, True)
        return None
    explicit = config.get(KEY_LOCAL_TOOLS)
    if explicit is not None:
        config.set(KEY_LOCAL_TOOLS, explicit is True or str(explicit).lower() in ("1", "true", "yes", "on"))
        return None
    config.set(KEY_LOCAL_TOOLS, False)
    if not env_only or config.get("permissions.mode"):
        return None
    from ai_runtime_rex.core.guard.engine import engine_available, engine_explicit, engine_of
    if docker is None:
        docker = engine_available(engine_of(config))
    if docker:
        return None
    if engine_explicit(config):  # the guard was asked for by name: never fall back to local tools silently
        raise UsageError(f"the Docker guard engine {engine_of(config)!r} (docker_guard.engine) was not found; "
                         "install it, fix docker_guard.engine, or choose local tools explicitly with --local-tools")
    config.set(KEY_LOCAL_TOOLS, True)
    return "tools: local (Docker not found) - reads allowed, every write or command asks first"


def apply_permission_store(config: Config, environ: Any = None) -> None:
    """Env-only mode writes nothing outside the workspace: "allow always" answers last for the session, unless
    ``AI_REX_PERMISSIONS_FILE`` names a file that keeps them (an explicit ``permissions.persist`` is kept)."""
    env = os.environ if environ is None else environ
    path = env.get("AI_REX_PERMISSIONS_FILE")
    if path:
        config.set("permissions.store_file", path)
        config.set(KEY_PERSIST, True)
    elif config.get(KEY_PERSIST) is None:
        config.set(KEY_PERSIST, False)


def apply_agent_policy(config: Config, selection: Any) -> None:
    """Step budget, tool choice and tool offering of the agent (its ``AgentPolicy``): config ``agent.max_steps`` /
    ``agent.tool_choice`` / ``agent.offer_tools`` (env ``AI_REX_AGENT__MAX_STEPS`` / ``..__TOOL_CHOICE`` /
    ``..__OFFER_TOOLS`` or a YAML config) > rex.config ``[agent]`` (``selection``, a ``rexconfig.Selection``) >
    built-in default (60 steps, auto, tools offered). A bad value raises :class:`UsageError`."""
    lookup = getattr(selection, "agent", None)
    if callable(lookup):
        for key in ("max_steps", "tool_choice", "offer_tools"):
            setting = lookup(key)
            if setting is not None and config.get(f"agent.{key}") is None:
                config.set(f"agent.{key}", setting.value)
    from ai_runtime_rex.core.agent.policy import AgentPolicy
    try:
        AgentPolicy.from_config(config)
    except ValueError as exc:  # a bad env value or YAML entry; rex.config values were checked at parse time
        raise UsageError(f"agent setting: {exc}") from None


def apply_allow_buffer(config: Config, flag: Any = None, env_only: bool = True, environ: Any = None,
                       file: Any = None) -> str:
    """Set ``permissions.allow_buffer_size``: flag > ``AI_REX_ALLOW_BUFFER`` > config (env
    ``AI_REX_PERMISSIONS__ALLOW_BUFFER_SIZE`` or a YAML config) > rex.config ``[permissions]`` (``file``, a
    ``rexconfig.Setting``) > 1024 (env-only mode). Returns where the value came from.

    Outside env-only mode (YAML ``--config``, bridges) the buffer is on only when the flag, the variable or a
    config file sets it. Raises ValueError for a value outside 0..1000000.
    """
    from ai_runtime_rex.core.permissions.allow_buffer import DEFAULT_SIZE, ENV_SIZE, parse_size
    env = os.environ if environ is None else environ
    if flag is not None:
        config.set(KEY_ALLOW_BUFFER, parse_size(flag))
        return "flag --allow-buffer"
    if env.get(ENV_SIZE):
        try:
            config.set(KEY_ALLOW_BUFFER, parse_size(env[ENV_SIZE]))
        except ValueError as exc:
            raise ValueError(f"{ENV_SIZE}: {exc}") from None
        return f"env {ENV_SIZE}"
    if config.get(KEY_ALLOW_BUFFER) is not None:
        config.set(KEY_ALLOW_BUFFER, parse_size(config.get(KEY_ALLOW_BUFFER)))
        return "env AI_REX_PERMISSIONS__ALLOW_BUFFER_SIZE / config file"
    if file is not None:
        config.set(KEY_ALLOW_BUFFER, file.value)
        return f"file {file.where}"
    if env_only:
        config.set(KEY_ALLOW_BUFFER, DEFAULT_SIZE)
        return "default"
    return "default (off)"


def print_effective_config(config: Config, selection: Any, origins: dict, legacy: Any = None, env_file: Any = None,
                           out: Any = None) -> None:
    """``--show-config``: every effective setting and where it came from. API keys show only as set / missing."""
    out = out or sys.stdout
    lite = config.get("liteLLM", {}) or {}
    file_src = "config file (YAML / .env)" if (legacy or env_file) else None

    def row(name: str, value: Any, origin: str) -> None:
        print(f"  {name:<18} {value!s:<40} [{origin}]", file=out)

    print("ai-rex settings (precedence: flag > env > rex.config > default)", file=out)
    _print_source(selection, legacy, env_file, row, out)
    for name in ("provider", "base_url", "model"):
        row(name, lite.get(name, "-"), file_src or origins.get(name, "default"))
    key = lite.get("api_key")
    if file_src:
        row("api key", "set" if key and key != "none" else "missing", file_src)
    else:
        text = origins.get("api_key", "missing")
        state, _, why = text.partition(" ")
        row("api key", state, why.strip("()") or "-")
    row("timeout", lite.get("timeout", 600.0), file_src or origins.get("timeout", "default"))
    row("max_tokens", lite.get("max_tokens", "per model"), file_src or origins.get("max_tokens", "default"))
    _print_context_window(config, lite, origins, file_src, row)
    row("shell", config.get(KEY_SHELL) or "auto", origins.get("shell", "default"))
    if config.get(KEY_SHELL_PATH):
        row("shell_path", config.get(KEY_SHELL_PATH), origins.get("shell", "default"))
    size = config.get(KEY_ALLOW_BUFFER)
    row("allow_buffer_size", "off" if size in (None, 0) else size, origins.get("allow_buffer_size", "default"))


def _print_source(selection: Any, legacy: Any, env_file: Any, row: Callable[..., None], out: Any) -> None:
    """The config file and backend lines of ``--show-config``."""
    if legacy or env_file:
        print(f"  {'config file':<18} {legacy or '-'}  (env file: {env_file or '-'})", file=out)
    elif selection.config is not None:
        print(f"  {'config file':<18} {selection.config.path}  ({selection.origin})", file=out)
    else:
        print(f"  {'config file':<18} none  ({selection.origin or 'not read'})", file=out)
    if selection.backend:
        row("backend", selection.backend, selection.backend_origin)
    elif not (legacy or env_file):
        row("backend", "-", "no --backend, AI_REX_BACKEND or [backend] default")


def _print_context_window(config: Config, lite: dict, origins: dict, file_src: Optional[str],
                          row: Callable[..., None]) -> None:
    """The context_window line of ``--show-config``."""
    window, models = config.get("agent.context_window"), config.get("models") or {}
    entry = models.get(lite.get("model"), {}) if isinstance(models, dict) else {}
    if window and os.environ.get(CONTEXT_ENV):
        row("context_window", window, f"env {CONTEXT_ENV}")
    elif isinstance(entry, dict) and entry.get("context_window"):
        row("context_window", entry["context_window"], origins.get("context_window", "config file"))
    elif window:
        row("context_window", window, file_src or "config")
    else:
        row("context_window", "per model", "default (probe, built-in table, else 32k)")


def context_where(selection: Any, legacy: Any = None, env_file: Any = None) -> dict[str, str]:
    """Where to set the context size, worded for the config actually in use (for the startup warning)."""
    if legacy or env_file:
        path = legacy or env_file
        return {"how": f"set models.{{model}}.context_window in {path}"}
    conf = getattr(selection, "config", None)
    if conf is not None:
        name = selection.backend
        section = f"[backend.{name}]" if name else "a [backend.NAME] section"
        return {"how": f"set context_window in {section} of {conf.path}"}
    if getattr(selection, "origin", "") == "":  # the YAML config of the user (bridge modes, no rex.config)
        return {"how": "set models.{model}.context_window in the YAML config (see config_dir() / config.yaml)"}
    return {"how": "no config file is read (use --config PATH to a rex.config and set context_window in its "
                   "[backend.NAME] section)"}
