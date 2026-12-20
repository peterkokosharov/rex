#!/usr/bin/env python3
# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""Tiny OpenAI-compatible gateway in front of the local Claude Code CLI.

Lets rex (or any OpenAI-compatible client) use a Claude model through the
locally logged-in `claude` CLI, without an API key.

Tools are emulated, executed by the client: `claude` itself always runs with
its own tools disabled (`--tools ""`, plus `--permission-mode dontAsk` and
`--disable-slash-commands` when the CLI lists them), so the model can never act
on the gateway machine by itself. When a request has `tools` (and
tool_choice is not "none"), the gateway describes them in the prompt, asks for
a JSON envelope {"tool_calls":[...]} or {"content":...}, checks the proposed
calls against the tool schemas (one retry for a broken reply) and returns them
as OpenAI `tool_calls` with finish_reason "tool_calls". The client runs the
tools and sends the results back as role=tool messages, which the gateway
shows to the model as untrusted data. The envelope is read from the CLI's plain
text reply; `--json-schema` is not passed by default, because the CLI then forces
its own StructuredOutput tool and the model can lose the call (2026-11-28).
When the model slips into Claude's native XML call markup instead of the envelope,
that markup is parsed and validated the same way, but only when it is the reply's
tool part (never markup quoted in prose or a code block). Every turn after tool
results repeats the envelope rule in [Reply].

Usage:
    python scripts/claude_cli_gateway.py [--port 4000] [--default-model haiku] [--token-file F]
                                         [--max-concurrent 4] [--allow-unsafe] [--json-schema]

The token comes from --token-file F, else --token T (visible in the process
list, so a warning is printed), else the AI_REX_GATEWAY_TOKEN environment variable
(the old name REX_GATEWAY_TOKEN still works as a fallback).

Binds to 127.0.0.1 only. Requests whose Host header is not 127.0.0.1 or
localhost are refused (DNS rebinding), POST bodies must be application/json,
and with a token every request needs "Authorization: Bearer <token>".
Each CLI call runs in its own private temporary directory, removed afterwards,
with --safe-mode (no user CLAUDE.md/memory/settings; login kept) when the CLI has it.
`claude --help` is probed once at startup; if that fails the gateway refuses to start unless
--allow-unsafe is given. At most --max-concurrent claude processes run at once (default 4);
a timed-out call kills the whole process tree.
Logs method, path, model, duration and status only (in tool mode also the
counts tools=N calls=K retry=0/1; never prompt or argument text).

The code lives in the ``cgw`` package next to this script (see ``cgw/__init__.py``); this file is the entry point
kiko starts (``<python> -I claude_cli_gateway.py --port P --token-file F``) and re-exports the package's names.
A deployment copies this file together with the ``cgw/`` folder. Tunables and hooks are patched where they live
(``cgw.prompt.MAX_PROMPT_CHARS``, ``cgw.turn.MIN_RETRY_SECONDS``, ``cgw.process.kill_tree``); they are not
re-exported here, so a patch of the old top-level name fails loudly instead of doing nothing.
"""

from __future__ import annotations

import argparse
import errno
import hmac  # noqa: F401  (re-exported: tests patch gw.hmac.compare_digest)
import os
import subprocess  # noqa: F401  (re-exported: tests patch gw.subprocess.Popen / run)
import sys
from pathlib import Path
from typing import Any

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:  # `python -I` never puts the script folder on sys.path; the cgw package lives there
    sys.path.insert(0, _HERE)

from cgw import envelope, errors, native, process, prompt, reply, request, responses, schema, server, turn  # noqa: E402
from cgw.envelope import MAX_ARGS_BYTES, MAX_CALLS, is_bare_json_answer, parse_envelope, validate_envelope  # noqa: E402
from cgw.errors import GatewayError, ProtocolError  # noqa: E402
from cgw.native import looks_like_native_call, parse_native, parse_native_inline, scrub_wrapper_residue  # noqa: E402
from cgw.process import build_command, cli_flags, popen_group_kwargs, run_claude, safe_which  # noqa: E402
from cgw.prompt import (  # noqa: E402
    ENVELOPE_SCHEMA, SYSTEM_PROMPT_LINE, flatten_messages, render_tool_prompt, retry_prompt)
from cgw.reply import has_embedded_envelope, interpret_reply, looks_like_attempted_call, salvage_envelope  # noqa: E402
from cgw.request import ALIASES, MAX_TOOL_SCHEMA_BYTES, MAX_TOOLS, ToolSpec, tool_spec, valid_model  # noqa: E402
from cgw.responses import completion_body, error_body, openai_tool_calls, sse_events  # noqa: E402
from cgw.schema import check_args, coerce_integers  # noqa: E402
from cgw.server import (  # noqa: E402
    DEFAULT_MAX_CONCURRENT, DEFAULT_MODEL, DEFAULT_PORT, DEFAULT_TIMEOUT, HOST, MAX_BODY, GatewayHandler,
    GatewayServer, host_allowed, make_server, token_ok)
from cgw.turn import NUDGE, looks_like_tool_refusal, run_tool_turn, sum_usage, wants_nudge  # noqa: E402

__all__ = [
    "ALIASES", "DEFAULT_MAX_CONCURRENT", "DEFAULT_MODEL", "DEFAULT_PORT", "DEFAULT_TIMEOUT", "ENVELOPE_SCHEMA",
    "GatewayError", "GatewayHandler", "GatewayServer", "HOST", "LEGACY_TOKEN_ENV", "MAX_ARGS_BYTES", "MAX_BODY",
    "MAX_CALLS", "MAX_TOOLS", "MAX_TOOL_SCHEMA_BYTES", "NUDGE",
    "ProtocolError", "SYSTEM_PROMPT_LINE", "TOKEN_ENV", "ToolSpec", "build_command", "check_args", "cli_flags",
    "coerce_integers", "completion_body", "envelope", "error_body", "errors", "flatten_messages",
    "has_embedded_envelope", "host_allowed", "interpret_reply", "is_bare_json_answer",
    "looks_like_attempted_call", "looks_like_native_call", "looks_like_tool_refusal", "main", "make_server",
    "native", "openai_tool_calls", "parse_envelope", "parse_native", "parse_native_inline", "popen_group_kwargs",
    "process", "prompt", "render_tool_prompt", "reply", "request", "resolve_token", "responses", "retry_prompt",
    "run_claude", "run_tool_turn", "safe_which", "salvage_envelope", "schema", "scrub_wrapper_residue", "server",
    "sse_events", "sum_usage", "token_ok", "tool_spec", "turn", "valid_model", "validate_envelope", "wants_nudge",
]

TOKEN_ENV = "AI_REX_GATEWAY_TOKEN"
LEGACY_TOKEN_ENV = "REX_GATEWAY_TOKEN"  # old name, still read as a fallback
_ADDR_IN_USE = (errno.EADDRINUSE,)
_ADDR_DENIED = (errno.EACCES,)


def resolve_token(token: str | None, token_file: str | None, environ: Any = None) -> str | None:
    """Pick the bearer token: --token-file, else --token (warns), else $AI_REX_GATEWAY_TOKEN, else the old $REX_GATEWAY_TOKEN.

    Raises ValueError for an unreadable or empty token file, or both flags given.
    """
    if token and token_file:
        raise ValueError("use either --token or --token-file, not both")
    if token_file:
        try:
            with open(token_file, encoding="utf-8") as fh:
                value = fh.read().strip()
        except OSError as exc:
            raise ValueError(f"cannot read --token-file: {exc.strerror or exc}") from None
        if not value:
            raise ValueError("--token-file is empty")
        return value
    if token:
        print(f"warning: --token is visible in the process list; prefer --token-file or {TOKEN_ENV}",
              file=sys.stderr)
        return token
    env = os.environ if environ is None else environ
    return env.get(TOKEN_ENV) or env.get(LEGACY_TOKEN_ENV) or None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OpenAI-compatible gateway to the local Claude Code CLI")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--default-model", default=DEFAULT_MODEL,
                        help="haiku, sonnet, opus or a full id like claude-sonnet-4-6")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT, help="seconds per CLI call")
    parser.add_argument("--token", default=None,
                        help="if set, every request needs 'Authorization: Bearer <token>' "
                             f"(visible in the process list; prefer --token-file or ${TOKEN_ENV})")
    parser.add_argument("--token-file", default=None,
                        help="read the bearer token from this file (surrounding whitespace stripped)")
    parser.add_argument("--max-concurrent", type=int, default=DEFAULT_MAX_CONCURRENT,
                        help="at most this many claude processes at once (default %(default)s)")
    parser.add_argument("--allow-unsafe", action="store_true",
                        help="start even when 'claude --help' cannot be probed (privacy flags unknown)")
    json_schema = parser.add_mutually_exclusive_group()
    json_schema.add_argument("--json-schema", dest="json_schema", action="store_true", default=False,
                             help="in tool mode also pass the fixed envelope schema with --json-schema "
                                  "(not recommended: the CLI then forces its StructuredOutput tool and the "
                                  "model can lose the tool call)")
    json_schema.add_argument("--no-json-schema", dest="json_schema", action="store_false",
                             help="the default: parse the envelope from the plain text reply only")
    return parser


def _checked_args(parser: argparse.ArgumentParser, argv: list[str] | None) -> tuple[argparse.Namespace, str | None]:
    """Parsed arguments and the bearer token; argument errors exit through parser.error (status 2)."""
    args = parser.parse_args(argv)
    if args.max_concurrent < 1:
        parser.error("--max-concurrent must be at least 1")
    try:
        token = resolve_token(args.token, args.token_file)
    except ValueError as exc:
        parser.error(str(exc))
    if not valid_model(args.default_model):
        parser.error(f"invalid --default-model '{args.default_model}'")
    return args, token


def _unsafe_cli(flags: set[str] | None, allow_unsafe: bool) -> str | None:
    """Why this CLI must not be used without --allow-unsafe (its privacy flags are unknown or missing), or None."""
    if allow_unsafe:
        return None
    if flags is None:
        return ("error: could not run 'claude --help', so the privacy flags are unknown and your user "
                "CLAUDE.md/settings might be sent with every request; fix the CLI or pass --allow-unsafe")
    if "--safe-mode" in flags or "--setting-sources" in flags:
        return None
    return ("error: this claude CLI offers neither --safe-mode nor --setting-sources, so your user "
            "CLAUDE.md/settings and project settings would be sent with every request; "
            "upgrade the CLI or pass --allow-unsafe")


def _listen_error(exc: OSError, port: int) -> str:
    winerror = getattr(exc, "winerror", None)
    if exc.errno in _ADDR_IN_USE or winerror == 10048:
        return f"error: port {port} already in use (is another gateway running?)"
    if exc.errno in _ADDR_DENIED or winerror == 10013:
        return f"error: port {port} not allowed (in use exclusively, reserved, or privileged)"
    return f"error: cannot listen on {HOST}:{port}: {exc.strerror or exc}"


def _settings_note(flags: set[str] | None) -> str | None:
    """A startup note about which user/project settings reach the CLI; None with --safe-mode."""
    if flags is None:
        return "note: could not run 'claude --help'; safe mode unknown - user CLAUDE.md may be sent"
    if "--safe-mode" in flags:
        return None
    if "--setting-sources" in flags:
        return "note: this claude CLI has no --safe-mode; your user CLAUDE.md/settings load into every request"
    return "note: this claude CLI has no --safe-mode or --setting-sources; project and user settings may load"


def main(argv: list[str] | None = None) -> int:
    args, token = _checked_args(_parser(), argv)
    claude_bin = safe_which("claude")
    if not claude_bin:
        print("claude CLI not found on PATH (the current directory is never searched)", file=sys.stderr)
        return 2
    flags = cli_flags(claude_bin)
    problem = _unsafe_cli(flags, args.allow_unsafe)
    if problem:
        print(problem, file=sys.stderr)
        return 2
    try:
        gateway = make_server(args.port, args.default_model, claude_bin, args.timeout, token=token,
                              flags=flags, max_concurrent=args.max_concurrent, json_schema=args.json_schema)
    except OSError as exc:
        print(_listen_error(exc, args.port), file=sys.stderr)
        return 1
    note = _settings_note(flags)
    if note:
        print(note, file=sys.stderr)
    if not token:
        print("note: no token set; any local process can use this gateway (and your Claude login). "
              f"Use --token-file or ${TOKEN_ENV}.", file=sys.stderr)
    print(f"claude-cli-gateway on http://{HOST}:{args.port}/v1 (default model {args.default_model})",
          file=sys.stderr)
    try:
        gateway.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        gateway.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
