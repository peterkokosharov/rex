# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# LLM: nvidia nemotron ultra, claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""The ai-rex command line: the argument parser and small questions about raw arguments (moved out of
``runtime/__main__.py``, cleanup plan step 10). The flags are added in the order ``--help`` shows them."""

from __future__ import annotations

import argparse

from ai_runtime_rex.core.permissions import skip
from pathlib import Path

import ai_runtime_rex.core as runtimelib
from ai_runtime_rex.core.agent.cli_hints import positive_tokens


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-rex",
        description="Claude-like runtime for OpenAI-compatible models via LiteLLM proxy",
    )
    _add_config_flags(parser)
    _add_request_flags(parser)
    _add_run_flags(parser)
    _add_output_flags(parser)
    _add_mcp_flags(parser)
    _add_tool_flags(parser)
    parser.add_argument("prompt", nargs="*", help="Prompt to send to the agent (if omitted, starts interactive mode)")
    return parser


def _add_config_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--version", action="version", version="%(prog)s " + runtimelib.__version__)
    parser.add_argument("--config", type=Path, default=None, metavar="PATH",
                        help="Settings file: a rex.config (INI; default <install>/rex.config, env AI_REX_CONFIG), "
                             "or an older config.yaml (.yaml/.yml)")
    parser.add_argument("--backend", default=None, metavar="NAME",
                        help="Use the [backend.NAME] section of rex.config (env AI_REX_BACKEND, else [backend] default)")
    parser.add_argument("--show-config", action="store_true",
                        help="Print the effective settings and where each came from (flag/env/file/default), then exit")
    parser.add_argument("--env-file", type=Path, default=None, help="Path to .env file")


def _add_request_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-m", "--model", default=None, help="Model alias/id (env AI_REX_MODEL, default sonnet)")
    parser.add_argument("-i", "--input", default=None, dest="input_text", metavar="TEXT",
                        help="One-shot: prompt text (piped stdin / -f content is attached to it)")
    parser.add_argument("-f", "--input-file", default=None, metavar="PATH",
                        help="One-shot: read the prompt from PATH ('-' = stdin)")
    parser.add_argument("-o", "--output", default="-", metavar="PATH", help="Write the answer to PATH ('-' = stdout, default)")
    parser.add_argument("--append", action="store_true", help="Append to the --output file instead of overwriting")
    parser.add_argument("-p", "--port", type=int, default=None, help="Local gateway port (env AI_REX_PORT, default 4000)")
    parser.add_argument("--base-url", default=None, help="Gateway base URL, wins over --port (env AI_REX_BASE_URL)")
    parser.add_argument("--provider", choices=("auto", "openai", "anthropic", "gemini"), default=None,
                        help="API dialect (env AI_REX_PROVIDER, default auto = OpenAI-compatible)")
    parser.add_argument("--api-key-env", default=None, metavar="NAME",
                        help="Name of the environment variable that holds the API key (the key itself is never an argument)")
    parser.add_argument("--system", default=None, metavar="TEXT|@FILE", help="Extra system instructions")
    parser.add_argument("--profile", action="append", default=[], metavar="LAYERS",
                        help="Instruction layers, e.g. programming/java (repeatable or comma-separated; 'auto' = "
                             "detect from the workspace (default), 'base' = base layer only; env AI_REX_PROFILE)")
    parser.add_argument("--context", type=positive_tokens, default=None, metavar="N",
                        help="Context window of the model in tokens (beats endpoint, table and config)")
    parser.add_argument("--max-tokens", type=int, default=None, help="Maximum answer tokens")
    parser.add_argument("--temperature", type=float, default=None, help="Sampling temperature")
    parser.add_argument("--timeout", type=float, default=None, help="HTTP timeout in seconds (env AI_REX_TIMEOUT, default 600)")
    parser.add_argument("--no-tools", action="store_true", help="One-shot without any tools (plain chat)")


def _add_run_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--session", default=None, metavar="ID",
                        help="One-shot: keep the conversation in session ID (created if new; letters, digits, - _)")
    parser.add_argument("--continue", action="store_true", dest="continue_last",
                        help="One-shot: continue the latest session started in this folder")
    parser.add_argument("--non-interactive", action="store_true",
                        help="Never ask: a tool call that would need permission is denied (exit 3)")
    parser.add_argument("--cwd", "--workspace", default=None, dest="cwd", metavar="DIR", help="Run in DIR (the workspace)")


def _add_output_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--stream", action="store_true", help="Print the answer as it arrives (default)")
    parser.add_argument("--log-file", default=None, metavar="PATH", help="Write log lines to PATH instead of stderr")
    parser.add_argument("--log-format", choices=("text", "json"), default="text", help="Log line format")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    parser.add_argument("--jsonl", "--ui-jsonl", action="store_true", dest="jsonl", help="JSON-lines stdio bridge for external UIs (e.g. a C++ TUI)")
    parser.add_argument("--acp", action="store_true", help="Agent Client Protocol server for editors (JetBrains AI Assistant, VS Code ACP clients)")
    parser.add_argument("--no-stream", action="store_true", help="Print the answer only when complete")
    parser.add_argument("-v", "--verbose", action="count", default=0, help="More logging (-v tools, -vv debug)")
    parser.add_argument("-q", "--quiet", action="store_true", help="Errors only")


def _add_mcp_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mcp-config", action="append", default=[], metavar="PATH",
                        help='MCP servers from a JSON file {"mcpServers": {...}} (repeatable; env AI_REX_MCP_CONFIG, '
                             'a list separated by the path separator)')
    parser.add_argument("--mcp", action="append", default=[], metavar="NAME=COMMAND",
                        help='Inline MCP server, e.g. --mcp "demo=python server.py --flag" or NAME=https://host/mcp (repeatable)')
    parser.add_argument("--no-mcp", action="store_true", help="Ignore all MCP servers (also those from env or --config)")
    parser.add_argument("--mcp-allow", action="append", default=[], metavar="PATTERN",
                        help="Allow MCP tools without asking: SERVER, SERVER__TOOL or a glob such as 'demo__read_*' (repeatable)")
    from ai_runtime_rex.core.mcp.cliconfig import add_cli_flags as add_mcp_flags
    add_mcp_flags(parser)  # --mcp-trust-readonly


def _add_tool_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--shell", choices=("auto", "bash", "powershell", "cmd"), default=None,
                        help="Shell for the bash tool and ! commands (default auto: Git Bash on Windows, else "
                             "PowerShell, else cmd; bash elsewhere; env AI_REX_SHELL, config tools.shell)")
    parser.add_argument("--allow-buffer", default=None, metavar="N",
                        help="Size of the allow buffer in paths (0 = off, max 1000000; env AI_REX_ALLOW_BUFFER, "
                             "config permissions.allow_buffer_size, default 1024)")
    parser.add_argument("--allow-buffer-list", action="store_true",
                        help="Print the allow buffer of the workspace (paths, kind, last used) and exit")
    parser.add_argument("--unsafe-local-tools", "--local-tools", action="store_true", dest="unsafe_local_tools", help="DEV ONLY: run tools locally without Docker guard")
    skip.add_flag(parser)


def _legacy_config_arg(argv: list[str]) -> bool:
    """True when ``--config`` names an older YAML config (a rex.config keeps the env-first modes)."""
    from ai_runtime_rex.runtime.rexconfig import is_legacy
    for i, arg in enumerate(argv):
        if arg == "--config" and i + 1 < len(argv):
            return is_legacy(argv[i + 1])
        if arg.startswith("--config="):
            return is_legacy(arg.split("=", 1)[1])
    return False


_FLAG_ARITY: dict[str, int] = {}


def _flag_arity() -> dict[str, int]:
    """ai-rex option string -> number of values it takes (0 for switches)."""
    if not _FLAG_ARITY:
        for action in create_parser()._actions:
            takes = 0 if action.nargs == 0 else 1
            for opt in action.option_strings:
                _FLAG_ARITY[opt] = takes
    return _FLAG_ARITY


def _only_flags(words: list[str]) -> bool:
    """True when ``words`` are nothing but known ai-rex flags and their values (``--timeout 600 -m haiku``)."""
    arity = _flag_arity()
    i = 0
    while i < len(words):
        word = words[i]
        name = word.split("=", 1)[0]
        if name not in arity:
            return False
        i += 1 if "=" in word or arity[name] == 0 else 2
    return bool(words) and i == len(words)
