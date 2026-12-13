# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Small command-line helpers of the one-shot runner that are not about parsing: the ``--context`` value check and
the stderr note for a model whose context window is unknown. Kept out of ``runtime/`` (the app line budget)."""

from __future__ import annotations

import argparse
import difflib
import logging
import os
from typing import Any, Callable, Optional

_NOTED: set[str] = set()


def positive_tokens(text: str) -> int:
    """argparse ``type=`` of ``--context``: a positive token count (``_`` allowed)."""
    try:
        value = int(text.replace("_", ""))
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid token count {text!r}") from None
    if value <= 0:
        raise argparse.ArgumentTypeError("the context window must be a positive number of tokens")
    return value


def context_note(status: dict[str, Any], log: logging.Logger = logging.getLogger("ai-rex")) -> None:
    """One warning line per model whose window is only the assumed default, before anything is compacted."""
    model = str(status.get("model", ""))
    if status.get("source") != "default" or model in _NOTED:
        return
    _NOTED.add(model)
    log.warning("context window of model %s is unknown; assuming %d tokens (input is compacted above 90%% of it); "
                "override with --context N or AI_REX_AGENT__CONTEXT_WINDOW=N", model, int(status.get("limit", 0)))


def print_context_window(config: Any, lite: dict, origins: dict, file_src: Optional[str],
                         row: Callable[..., None], env_name: str) -> None:
    """The context_window line of ``--show-config``."""
    window, models = config.get("agent.context_window"), config.get("models") or {}
    entry = models.get(lite.get("model"), {}) if isinstance(models, dict) else {}
    if config.get("cli.context_window"):
        row("context_window", config.get("cli.context_window"), "flag --context")
    elif window and os.environ.get(env_name):
        row("context_window", window, f"env {env_name}")
    elif isinstance(entry, dict) and entry.get("context_window"):
        row("context_window", entry["context_window"], origins.get("context_window", "config file"))
    elif window:
        row("context_window", window, file_src or "config")
    else:
        row("context_window", "per model", "default (probe, built-in table, else 32k)")


def unknown_option_error(argv: list[str], parser: argparse.ArgumentParser) -> Optional[str]:
    """Fail-fast check of the raw arguments before parsing: a bare ``-`` that is not the value of ``-f`` / ``-o`` (the
    documented stdin / stdout markers), or an option the parser does not know, gets a one-line message with a
    suggestion (``difflib``); None when all is fine. Everything after ``--`` is data."""
    options = {opt: (0 if a.nargs == 0 else 1) for a in parser._actions for opt in a.option_strings}
    i, prompt_started = 0, False  # a bare ``-`` is a prompt word once the prompt began (``ai-rex a - b``)
    while i < len(argv):
        word = argv[i]
        if word == "--":
            return None
        name = word.split("=", 1)[0]
        if word == "-":
            if not prompt_started:
                return "unknown option '-'; did you mean -m MODEL?"
            i += 1
            continue
        if name in options:
            i += 1 if "=" in word or options[name] == 0 else 2
            continue
        if _looks_unknown(word, name, options):
            near = difflib.get_close_matches(name, list(options), n=1, cutoff=0.8)  # a weak guess is worse than none
            return f"unknown option '{name}'" + (f"; did you mean {near[0]}?" if near else " (see --help)")
        prompt_started = prompt_started or not word.startswith("-")
        i += 1
    return None


def _looks_unknown(word: str, name: str, options: dict[str, int]) -> bool:
    """An option-like word (not a prompt word, a number or a known abbreviation / clustered short flag)."""
    if not word.startswith("-") or " " in word or word.lstrip("-").replace(".", "", 1).isdigit():
        return False
    if word.startswith("--"):
        return not any(o.startswith(name) for o in options if o.startswith("--"))
    return word[:2] not in options  # -mfoo, -vv: the first letter is a real flag
