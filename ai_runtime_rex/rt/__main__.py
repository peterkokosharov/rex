# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""``rex rt`` with no arguments: the rexlib prompt (``rexlib.cli``) with the rex banner, tools and rules."""

import sys

from rexlib import GatewayConfig, cli, detect_container

from ai_runtime_rex.core.cli.jsonl_bridge import force_utf8_stdio
from ai_runtime_rex.rt.parts import banner, config_path, default_tools, options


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
        return cli.workflow(cfg, env, tools=default_tools(), options=options())
    except ValueError as exc:  # the gateway refused the file at start (ConfigError); turns never get here
        print(f"rex rt: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
