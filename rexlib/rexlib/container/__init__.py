# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""Where does this runtime live? One frozen ``Container`` answers it, like an old CGI User-Agent (Lynx or
Netscape): the app picks its renderer from it, the logic stays one.

    from rexlib.container import detect_container

    here = detect_container()                     # or detect_container(channel="gui", config=app_dir / "container.toml")
    here.host_app, here.mode, here.channel        # "intellij", "native", "cli"
    here.source_of("host_app")                    # "detected: TERMINAL_EMULATOR=JetBrains-JediTerm"

- Fields: ``os`` (``OsInfo``: system, release, distro, machine), ``host_app`` (``HOST_APPS``), ``mode`` (native,
  docker, sandbox, embedded) with ``hints`` (wsl, ci, codespaces, flatpak, podman), ``channel`` (tui, gui, web, cli,
  embedded), ``interactive`` and ``evidence`` (``(field, value, source)`` for every value).
- Precedence per field: arguments in code > a TOML config file the app names > ``REX_CONTAINER``
  (``key=value;key=value``) > detection. Config and environment are strict; a broken one is refused as a whole and
  recorded as ``Evidence("refused", reason, source)``.
- ``embedded`` (mode or channel) is declared by the host app, never guessed.
- Detection reads only environment variables, a few small files and parent process names (Linux ``/proc``, Windows
  ``ctypes``); no network, no subprocess, never raises, an unknown value is ``"unknown"``. Inject a ``Probe`` to test.

These are HINTS ONLY. Never use them for a security decision: whoever starts the process controls every source.
"""

from .model import (CHANNELS, DECLARABLE, HINTS, HOST_APPS, MODES, UNKNOWN, Container, ContainerError, Evidence,
                    OsInfo)
from .probe import Probe
from .resolve import ENV_VAR, detect_container, load_config, parse_env

__all__ = ["CHANNELS", "DECLARABLE", "ENV_VAR", "HINTS", "HOST_APPS", "MODES", "UNKNOWN", "Container",
           "ContainerError", "Evidence", "OsInfo", "Probe", "detect_container", "load_config", "parse_env"]
