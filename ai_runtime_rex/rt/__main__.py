# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex rt`` with no arguments: the rexlib prompt (``rexlib.cli``) with the rex banner, tools and rules."""

import sys

from rexlib import GatewayConfig, cli, detect_container

from ai_runtime_rex.core.cli.jsonl_bridge import force_utf8_stdio
from ai_runtime_rex.rt.parts import banner, config_path, default_tools, first_base_url, options, rex_gate


def main() -> int:
    force_utf8_stdio()  # cp1252/cp1251 consoles: never fail on the banner glyphs
    try:
        cfg = GatewayConfig.from_toml(config_path())
    except (OSError, ValueError) as exc:  # missing file, bad TOML, ConfigError (never shows a key)
        print(f"rex rt: {exc}", file=sys.stderr)
        return 2
    print(banner(cfg))
    env = detect_container(channel="cli")
    try:
        gate = rex_gate()  # the user's permission rules and hooks, as in "rex rt ARGS"
        tools = default_tools(gate)
        return cli.workflow(cfg, env, tools=tools, options=options(gate=gate, tools=tools, base_url=first_base_url(cfg)))
    except ValueError as exc:  # the gateway refused the file at start (ConfigError); turns never get here
        print(f"rex rt: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
