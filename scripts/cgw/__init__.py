# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, nvidia-nemotron-super, claude-sonnet-5-5
# Licensed under MIT License

"""The Claude CLI gateway ("cgw") as a package; ``scripts/claude_cli_gateway.py`` is its entry point.

Modules, in import order (each imports only modules above it):

- ``errors``    GatewayError (HTTP status + OpenAI error type), ProtocolError (the model broke the protocol)
- ``request``   request parsing: model names, message text, tools and tool_choice (``tool_spec``)
- ``schema``    the small JSON Schema subset the tool arguments are checked against
- ``envelope``  the JSON envelope {"tool_calls": [...]} / {"content": ...}: parse and validate
- ``native``    Claude's native XML call markup, read when the model slips out of the envelope
- ``prompt``    the stdin prompt: plain chat (``flatten_messages``) and tool mode (``render_tool_prompt``)
- ``reply``     one CLI reply -> (content, calls): envelope, native markup, salvage (``interpret_reply``)
- ``turn``      one tool-mode request with its single retry or nudge (``run_tool_turn``)
- ``responses`` OpenAI response bodies and SSE chunks
- ``process``   the ``claude`` command line, the startup flag probe and the process runner
- ``server``    the loopback HTTP server: Host and token checks, concurrency slots, streaming

Only ``native`` and ``process`` know Claude itself; the rest is the generic part a gateway in front of another
CLI would share.
"""
