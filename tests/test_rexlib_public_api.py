# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""rexlib public API snapshots (rexlib design section 5, R10; started empty in step S1).

PROMISED is the 1.0 stability promise: ``rexlib.__all__`` (core and gateway tiers). UNSTABLE_0X lists the 0.x
names (agent tier, app kit, bridges) as ``module:name``: a change there is visible here but allowed in any minor
release. A 0.x name must never be re-exported from ``rexlib``. Each move step adds its names to the matching
snapshot in the same commit; the signature snapshots of ``run``, ``OpenAIChat``, ``Gateway`` and ``Storage`` join
when those names exist (steps S4, S6, G2, DB1).
"""

from __future__ import annotations

import dataclasses
import importlib
import inspect

import rexlib

PROMISED: tuple[str, ...] = ("AnthropicMessages", "AuditEvent", "AuditSink", "ChatCompletion", "ChatCompletionChunk",
                             "ChatMessage", "ChatRequest", "ConfigError", "Container", "ContainerError",
                             "CostCapExceeded", "CostMeter", "Decision", "Gateway", "GatewayConfig",
                             "GatewayOptions", "JsonlAuditSink", "LedgerError", "Limits", "LoggingAuditSink",
                             "LoopHooks", "ModelPrices", "OpenAIChat", "PRESETS", "Preset", "Price", "Provider",
                             "ProviderError", "RunOptions", "RunResult", "RunStatus", "SqliteStorage", "Stop",
                             "Storage", "StorageAuditSink", "StorageError", "StreamInterrupted", "Tool", "ToolCall",
                             "ToolDecision", "ToolPolicy", "ToolRegistry", "ToolResult", "ToolSchema", "Usage",
                             "detect_container", "function_tool", "open_storage", "run")
UNSTABLE_0X: tuple[str, ...] = tuple(f"rexlib.cli:{name}" for name in (
    "COMMANDS", "DEFAULT_PROMPT", "HELP", "HINT", "MODES", "CliOptions", "Console", "Permissions", "Session", "dispatch",
    "paste_input", "turn", "workflow"))
# Field names and order of every promised dataclass (positional construction depends on the order).
FIELDS: dict[str, tuple[str, ...]] = {
    "AuditEvent": ("ts", "target", "class_name", "model", "provider", "outcome", "ms", "status", "error",
                   "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "usd", "streamed",
                   "estimated", "priced", "spent", "cap", "extra", "kind"),
    "ChatCompletion": ("id", "model", "choices", "created", "object", "usage"),
    "ChatCompletionChunk": ("id", "model", "choices", "created", "object", "error", "usage"),
    "ChatMessage": ("role", "content", "tool_calls", "tool_call_id"),
    "ChatRequest": ("messages", "model", "tools", "tool_choice", "temperature", "max_tokens", "extra"),
    "Container": ("os", "host_app", "mode", "hints", "channel", "interactive", "evidence"),
    "GatewayConfig": ("models", "classes", "timezone", "cooldown", "connect_timeout", "read_timeout"),
    "GatewayOptions": ("storage", "clock", "monotonic", "env", "providers", "http_backend", "notice", "audit",
                       "audit_extra", "stream_deadline"),
    "Preset": ("provider", "base_url", "key_env"),
    "Price": ("input", "output", "cache_read", "cache_write"),
    "Limits": ("max_turns", "max_input_tokens", "max_output_tokens_per_call", "cost_cap_usd", "run_timeout",
               "tool_timeout", "max_tool_result_chars", "max_calls_per_tool", "max_concurrent_tools"),
    "LoopHooks": ("before_model", "around_tool", "on_usage", "on_token"),
    "RunOptions": ("model", "limits", "tool_policy", "cost_fn", "clock", "stream", "prices"),
    "RunResult": ("text", "status", "messages", "usage", "cost_usd", "turns", "tool_decisions", "reason",
                  "error", "estimated"),
    "Stop": ("status", "reason"),
    "ToolCall": ("id", "type", "function", "index"),
    "ToolDecision": ("call_id", "tool", "decision", "reason"),
    "ToolPolicy": ("enabled", "max_calls", "timeouts", "decide", "ask"),
    "ToolResult": ("tool_name", "success", "result", "error"),
    "ToolSchema": ("name", "description", "parameters"),
    "Usage": ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"),
}


def test_promised_snapshot():
    assert tuple(rexlib.__all__) == PROMISED, "rexlib.__all__ changed: update PROMISED on purpose (SemVer!)"
    assert list(rexlib.__all__) == sorted(rexlib.__all__)


def test_every_promised_name_resolves():
    for name in PROMISED:
        assert getattr(rexlib, name) is not None, name


def test_promised_dataclass_fields_snapshot():
    found = {name: tuple(f.name for f in dataclasses.fields(obj)) for name in PROMISED
             if dataclasses.is_dataclass(obj := getattr(rexlib, name))}
    assert found == FIELDS, "fields of a promised dataclass changed: update FIELDS on purpose (SemVer!)"


# Signatures of the promised callables (S4 OpenAIChat, S5 AnthropicMessages, S6 run, DB1 storage, G1 gateway
# configuration, G2 Gateway).
_PROVIDER_SIGNATURE = ("(base_url: 'str', api_key: 'ApiKey', model: 'str', *, timeout: 'float' = 300.0, "
                       "connect_timeout: 'float' = 10.0, http_backend: 'Any' = None, "
                       "deny: 'Iterable[str] | None' = None) -> 'None'")
SIGNATURES: dict[str, str] = {
    "AnthropicMessages": _PROVIDER_SIGNATURE, "OpenAIChat": _PROVIDER_SIGNATURE,
    "run": ("(provider: 'Provider', messages: 'Sequence[ChatMessage | Mapping[str, Any]]', "
            "tools: 'ToolRegistry | Iterable[Tool] | None' = None, hooks: 'LoopHooks | None' = None, *, "
            "options: 'RunOptions | None' = None) -> 'RunResult'"),
    "SqliteStorage": "(path: 'str | os.PathLike[str]' = ':memory:', *, clock: 'Callable[[], float]' = <built-in "
                     "function time>) -> 'None'",
    "open_storage": "(url: 'str', *, backends: 'Mapping[str, StorageFactory] | None' = None) -> 'Storage'",
    "detect_container": ("(*, channel: 'str | None' = None, mode: 'str | None' = None, host_app: 'str | None' = "
                         "None, interactive: 'bool | None' = None, config: 'str | os.PathLike[str] | None' = None, "
                         "probe: 'Probe | None' = None) -> 'Container'"),
    "Gateway": "(config: 'GatewayConfig', options: 'GatewayOptions | None' = None) -> 'None'",
    "CostCapExceeded": ("(class_name: 'str', spent: 'float', cap: 'float', resets_at: 'float') -> 'None'"),
    "GatewayConfig": ("(models: 'Mapping[str, ModelConfig]', classes: 'Mapping[str, ClassConfig]', "
                      "timezone: 'str | None' = None, cooldown: 'float' = 30.0, connect_timeout: 'float' = 10.0, "
                      "read_timeout: 'float' = 300.0) -> None"),
    "CostMeter": ("(storage: 'Storage', *, clock: 'Callable[[], float]' = <built-in function time>, "
                  "timezone: 'datetime.tzinfo | str | None' = None) -> 'None'"),
    "ModelPrices": ("(models: 'Mapping[str, Price | None]', classes: 'Mapping[str, Sequence[str]] | None' = None, "
                    "*, aliases: 'Mapping[str, Sequence[str]] | None' = None) -> 'None'"),
    "JsonlAuditSink": "(path: 'str | os.PathLike[str]') -> 'None'",
    "LoggingAuditSink": "(logger: 'logging.Logger | str' = 'rexlib.audit', level: 'int' = 20) -> 'None'",
    "StorageAuditSink": "(storage: 'Storage') -> 'None'",
    "StreamInterrupted": ("(error: 'ProviderError', partial: 'str', model: 'str', *, usage: 'Usage | None' = None, "
                          "estimated: 'bool' = False) -> 'None'"),
}
# G3: the price table, the cost meter and the audit sinks.
PRICES_SIGNATURES: dict[str, str] = {
    "from_config": "(config: 'GatewayConfig') -> 'ModelPrices'",
    "price": "(self, name: 'str') -> 'Price | None'",
    "cost": "(self, usage: 'Usage', model: 'str | None') -> 'float'",
    "for_target": "(self, target: 'str') -> 'TargetPrice'",
    "names": "(self) -> 'tuple[str, ...]'",
}
METER_SIGNATURES: dict[str, str] = {
    "charge": "(self, scope: 'str', usage: 'Usage', price: 'Price | None', **fields: 'Any') -> 'dict[str, Any]'",
    "record": "(self, entry: 'Mapping[str, Any]') -> 'None'",
    "spent": "(self, scope: 'str', since: 'float | None' = None) -> 'float'",
    "check": "(self, scope: 'str', cap: 'float | None') -> 'None'",
    "day": "(self) -> 'tuple[float, float]'",
}
CONFIG_SIGNATURES: dict[str, str] = {
    "from_dict": "(data: 'Mapping[str, Any]', *, presets: 'Mapping[str, Preset] | None' = None) -> 'GatewayConfig'",
    "from_toml": ("(path: 'str | PathLike[str]', *, presets: 'Mapping[str, Preset] | None' = None) -> "
                  "'GatewayConfig'"),
    "targets": "(self) -> 'tuple[str, ...]'",
}
GATEWAY_SIGNATURES: dict[str, str] = {
    "complete": "(self, target: 'str', request: 'ChatRequest') -> 'ChatCompletion'",
    "stream": "(self, target: 'str', request: 'ChatRequest') -> 'Iterator[ChatCompletionChunk]'",
    "provider": "(self, target: 'str') -> 'Provider'",
    "targets": "(self) -> 'tuple[str, ...]'",
    "healthy": "(self, model_id: 'str') -> 'bool'",
    "spent_today": "(self, class_name: 'str') -> 'float'",
    "close": "(self) -> 'None'",
}
PRESET_NAMES = ("anthropic", "openai", "openrouter", "gemini", "nvidia", "ollama", "kiko", "cgw")
RUN_STATUSES = ("complete", "max_tokens", "turn_limit", "token_limit", "cost_limit", "time_limit", "refused",
                "stopped", "error")
DECISIONS = ("allow", "ask", "deny")
METHODS: dict[str, tuple[str, ...]] = dict.fromkeys(("AnthropicMessages", "OpenAIChat", "Provider"),
                                                   ("complete", "stream"))
STORAGE_METHODS = ("append_audit", "query_audit", "record_cost", "spent", "save_session", "load_session",
                   "delete_session", "migrate", "close", "__enter__", "__exit__")
METHODS |= dict.fromkeys(("SqliteStorage", "Storage"), STORAGE_METHODS)
ERROR_KINDS = ("auth", "bad_request", "bad_response", "network", "rate_limit", "server", "storage", "timeout",
               "tls", "unsupported")


def test_promised_signatures_snapshot():
    found = {name: str(inspect.signature(getattr(rexlib, name))) for name in SIGNATURES}
    assert found == SIGNATURES, "signature of a promised callable changed: update SIGNATURES on purpose (SemVer!)"
    for name, methods in METHODS.items():
        assert all(callable(getattr(getattr(rexlib, name), m, None)) for m in methods), name


def test_gateway_config_and_presets_snapshot():
    config = rexlib.GatewayConfig
    found = {name: str(inspect.signature(getattr(config, name))) for name in CONFIG_SIGNATURES}
    assert found == CONFIG_SIGNATURES, "GatewayConfig methods changed: update on purpose (SemVer!)"
    assert tuple(rexlib.PRESETS) == PRESET_NAMES, "PRESETS changed: update PRESET_NAMES on purpose (SemVer!)"
    assert all(dataclasses.fields(p) and p.provider for p in rexlib.PRESETS.values())
    gateway = importlib.import_module("rexlib.gateway")
    assert {"ClassConfig", "ConfigError", "ModelConfig", "Preset", "Price", "PROVIDERS"} <= set(vars(gateway))
    assert issubclass(gateway.ConfigError, ValueError)


CONTAINER_VALUES = {"HOST_APPS": ("intellij", "vscode", "windows-terminal", "conhost", "apple-terminal", "iterm",
                                  "ssh", "tmux", "screen", "unknown"),
                    "MODES": ("native", "docker", "sandbox", "embedded"),
                    "CHANNELS": ("tui", "gui", "web", "cli", "embedded"),
                    "HINTS": ("ci", "codespaces", "flatpak", "podman", "wsl"),
                    "DECLARABLE": ("channel", "host_app", "interactive", "mode")}


def test_container_values_snapshot():
    container = importlib.import_module("rexlib.container")
    assert {name: getattr(container, name) for name in CONTAINER_VALUES} == CONTAINER_VALUES,         "rexlib.container values changed: update on purpose (SemVer!)"
    assert container.ENV_VAR == "REX_CONTAINER" and issubclass(container.ContainerError, ValueError)
    assert container.Evidence._fields == ("field", "value", "source")
    assert tuple(f.name for f in dataclasses.fields(container.OsInfo)) == ("system", "release", "distro", "machine")
    assert {"Probe", "load_config", "parse_env", "OsInfo", "Evidence"} <= set(container.__all__)


def test_run_status_values_snapshot():
    assert tuple(s.value for s in rexlib.RunStatus) == RUN_STATUSES
    assert rexlib.RunStatus.COMPLETE == "complete"  # a str enum: compares and serialises as its value
    assert tuple(d.value for d in rexlib.Decision) == DECISIONS and rexlib.Decision.ALLOW == "allow"


def test_testing_module_is_reachable_by_name():
    testing = importlib.import_module("rexlib.testing")
    assert {"FakeProvider", "reply", "tool_call", "chunks_of"} <= set(vars(testing))
    assert "FakeProvider" not in rexlib.__all__


def test_storage_module_is_reachable_by_name():
    storage = importlib.import_module("rexlib.storage")
    assert {"BACKENDS", "SCHEMA_VERSION", "StorageError", "StorageFactory"} <= set(vars(storage))
    assert tuple(storage.BACKENDS) == ("sqlite",)
    assert importlib.import_module("rexlib.storage.contract").CHECKS
    protocol = {n for n in vars(rexlib.Storage) if not n.startswith("_") or n in ("__enter__", "__exit__")}
    assert protocol == set(STORAGE_METHODS), "Storage protocol methods changed: update on purpose (SemVer!)"


def test_provider_error_kinds_snapshot():
    error = rexlib.ProviderError
    kinds = sorted(v for k, v in vars(error).items() if k.isupper() and isinstance(v, str))
    assert tuple(kinds) == ERROR_KINDS
    assert issubclass(error, RuntimeError)


def test_unstable_names_resolve_by_module_and_are_not_reexported():
    for entry in UNSTABLE_0X:
        module, name = entry.split(":")
        assert getattr(importlib.import_module(module), name) is not None, entry
        assert name not in rexlib.__all__, f"0.x name {name} re-exported from rexlib (R10)"
        doc = importlib.import_module(module).__doc__ or ""
        assert doc.startswith("Unstable (0.x)"), f"{module} docstring must start 'Unstable (0.x)'"


CLI_WORKFLOW = ("(config: 'GatewayConfig', container: 'Container', *, tools: 'ToolRegistry | Iterable[Tool]' = (), "
                "options: 'CliOptions | None' = None) -> 'int'")
CLI_OPTIONS = ("policy", "outward", "storage", "gateway_options", "target", "system", "prompt", "input_fn", "output",
               "limits", "stream")


def test_cli_snapshot():
    """0.x (R10): visible here, allowed to change in a minor release."""
    cli = importlib.import_module("rexlib.cli")
    assert str(inspect.signature(cli.workflow)) == CLI_WORKFLOW
    assert tuple(f.name for f in dataclasses.fields(cli.CliOptions)) == CLI_OPTIONS
    assert tuple(cli.COMMANDS) == ("help", "tools", "cost", "model", "class", "reset", "quit", "exit", "q")
    assert "cli" not in rexlib.__all__
    assert tuple(cli.__all__) == tuple(e.split(":")[1] for e in UNSTABLE_0X if e.startswith("rexlib.cli:"))


def test_errors_and_preset_are_promised():
    assert issubclass(rexlib.ConfigError, ValueError) and issubclass(rexlib.ContainerError, ValueError)
    assert issubclass(rexlib.LedgerError, rexlib.ProviderError) and issubclass(rexlib.StorageError, RuntimeError)
    assert rexlib.PRESETS["kiko"] == rexlib.Preset("openai-compatible", "http://127.0.0.1:4000/v1")


def test_gateway_snapshot():
    gateway = rexlib.Gateway
    found = {name: str(inspect.signature(getattr(gateway, name))) for name in GATEWAY_SIGNATURES}
    assert found == GATEWAY_SIGNATURES, "Gateway methods changed: update on purpose (SemVer!)"
    assert callable(gateway.__enter__) and callable(gateway.__exit__)
    assert issubclass(rexlib.CostCapExceeded, rexlib.ProviderError) and rexlib.CostCapExceeded.COST_CAP == "cost_cap"
    assert "cost_cap" not in ERROR_KINDS  # the kind lives on the subclass; ProviderError's kinds stay as they are


def test_prices_meter_and_audit_snapshot():
    for cls, expected in ((rexlib.ModelPrices, PRICES_SIGNATURES), (rexlib.CostMeter, METER_SIGNATURES)):
        found = {name: str(inspect.signature(getattr(cls, name))) for name in expected}
        assert found == expected, f"{cls.__name__} methods changed: update on purpose (SemVer!)"
    gateway = importlib.import_module("rexlib.gateway")
    assert (gateway.audit.OK, gateway.audit.ERROR, gateway.audit.REFUSED) == ("ok", "error", "refused")
    assert gateway.GATEWAY_CALL == "gateway.call" and rexlib.AuditEvent.__dataclass_params__.frozen
    assert tuple(f.name for f in dataclasses.fields(gateway.TargetPrice)) == ("target", "price")
    for sink in (rexlib.JsonlAuditSink, rexlib.LoggingAuditSink, rexlib.StorageAuditSink):
        assert callable(sink.__call__)
    assert "PriceTable" in importlib.import_module("rexlib.loop").__all__
