# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""How each runtime is called inside the box. All models come from kiko through the host proxy."""

from __future__ import annotations


def endpoint_env(base: str) -> list[str]:
    """Environment that points Claude Code (Anthropic format) and goose (OpenAI format) at the proxy."""
    return [f"ANTHROPIC_BASE_URL={base}", f"OPENAI_HOST={base}"]


def runtime_cmd(runtime: str, model: str, pair: tuple[str, str], prompt: str, base: str) -> tuple[list, list]:
    """(env assignments for `exec`, command) of one call. `pair` = (architect, executor); base = proxy URL."""
    env = endpoint_env(base)
    if runtime == "claude":
        env += [f"ANTHROPIC_DEFAULT_OPUS_MODEL={pair[0]}", f"ANTHROPIC_DEFAULT_SONNET_MODEL={pair[1]}",
                f"ANTHROPIC_DEFAULT_HAIKU_MODEL={pair[1]}", f"ANTHROPIC_SMALL_FAST_MODEL={pair[1]}"]
        return env, ["claude", "-p", prompt, "--model", model, "--dangerously-skip-permissions",
                     "--output-format", "json"]
    if runtime == "goose":
        return env + [f"GOOSE_MODEL={model}"], ["goose", "run", "--no-session", "--with-builtin", "developer",
                                                "-t", prompt]
    if runtime == "rex":
        return env, ["python", "-P", "-m", "ai_runtime_rex.cli.launch", "rt", "-i", prompt, "--config",
                     "/opt/rex-config/config.yaml", "--base-url", base + "/v1", "-m", model, "--non-interactive",
                     "--unsafe-local-tools", "--json", "--cwd", "/work"]
    raise ValueError(runtime)
