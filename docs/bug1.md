Fixed in a28196b (rex.config `context_window` in [backend.NAME]; warning names the config in use; --show-config row).

# Bug 1: Context Window Warning Not Resolved by YAML Config

Date: 2026-11-28  
Branch: `refactor/ai-runtime-rex`

## Symptom

When running `ai-rex` from a source checkout (no install folder), the following warning appears on every startup:

```
Context size of model nemotron-ultra is unknown (default 32k);
set models.nemotron-ultra.context_window in the configuration.
```

Even though `~/.config/ai-rex/config.yaml` contains:

```yaml
agent:
  context_window: 131072
```

## Root Cause

There are two config systems:

1. **YAML config** (`~/.config/ai-rex/config.yaml`) — used when there is an install folder.
2. **INI config** (`rex.config` in repo root) — used when running from a checkout (no install folder).

When running from a checkout, rex reads `rex.config` (INI format), not the YAML file. The `models.<name>.context_window` key is a YAML-only key and is not supported in the INI format. The `agent.context_window` key is supported in YAML but not in INI.

The warning message suggests `models.nemotron-ultra.context_window`, but this key is never read when using INI config.

## Resolution

Set the context window via environment variable:

```bash
export AI_REX_AGENT__CONTEXT_WINDOW=131072
```

This maps to `agent.context_window` in the config (see `Config._parse_env_key` and `resolve_context_window_info` in `core/agent/context.py`).

Alternatively, the wrapper script (`~/.local/bin/ai-rex`) includes this env var by default.

## Affected Files
- `runtime/__main__.py` — line 646: warning message
- `ai_runtime_rex/core/agent/context.py` — `resolve_context_window_info()` resolution order
- `ai_runtime_rex/core/config/config.py` — `Config.load()` / env overrides
- `ai_runtime_rex/core/config/paths.py` — `config_dir()` / `migrate_legacy_config()`

## Note
(Correction: a source checkout reads NO rex.config unless `--config` / `AI_REX_CONFIG` names one; the repo-root rex.config claim above was wrong. In that case the new warning text says to use `--config`.)

The `rex.config` INI format did not support `models` or `agent.context_window` sections. The only way to set the context window when running from a checkout is via the `AI_REX_AGENT__CONTEXT_WINDOW` environment variable. Consider adding `context_window` support to the INI config parser, or updating the warning message to suggest the env var instead of the YAML key.