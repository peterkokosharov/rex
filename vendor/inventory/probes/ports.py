# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Optional loopback port checks (behind ``--ports``): a TCP connect to 127.0.0.1, nothing is sent."""

from __future__ import annotations

from .env import Env

#: name -> port. Loopback only, so nothing leaves the machine.
PORTS = {"sonarqube": 9000, "kiko": 4000, "litellm": 4001, "postgresql": 5432, "ollama": 11434, "tomcat": 8080}


def port_checks(env: Env) -> dict:
    return {name: {"host": "127.0.0.1", "port": port, "listening": bool(env.tcp_open("127.0.0.1", port, 0.3))}
            for name, port in PORTS.items()}
