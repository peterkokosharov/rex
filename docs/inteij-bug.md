# IntelliJ Terminal / ACP Bug Notes for ai-rex

Date: 2026-11-28

## Problem

When running `ai-rex` in the IntelliJ built-in terminal (JediTerm), the terminal rendering breaks:
- Overlapping lines
- Broken pipe errors
- Box-drawing characters (`•`, `└`, `─`) and ANSI escape sequences (`\033[2K\r`) not handled properly
- Streaming output with `\r` carriage returns causes visual corruption

## Root Cause

IntelliJ's terminal emulator (JediTerm) does not fully support:
- ANSI escape sequences like `\033[2K\r` (clear line) used in `clear_line()`
- Unicode box-drawing characters combined with streaming output
- Rapid `\r`-based redraws during token streaming

The `clear_line()` function in `runtimelib/cli/ansi.py` uses `\033[2K\r` which JediTerm handles poorly.

## CLI Mode (Terminal)

### Working command
```bash
ai-rex
```

### If terminal breaks, use workarounds:
```bash
NO_COLOR=1 ai-rex                    # disable ANSI colors
NO_COLOR=1 ai-rex --no-stream        # disable streaming (cleaner output)
NO_COLOR=1 ai-rex --jsonl            # clean JSON-lines, no ANSI at all
```

### Notes
- `~/.local/bin` must be in PATH (it is by default for the user)
- kiko must be running on `127.0.0.1:4000`
- Config: `~/.config/ai-rex/config.yaml`

## ACP Mode (IntelliJ AI Assistant Panel)

ACP is a JSON-RPC server over stdio. It is NOT an interactive terminal tool.

### What NOT to do
- Do NOT run `ai-rex-acp` manually in the terminal — it will just sit there with a blinking cursor waiting for JSON-RPC messages. This is normal behavior, not a bug.

### How to configure in IntelliJ
1. Settings → Tools → AI Assistant → Agents
2. Add custom agent:
   - **Command:** `ai-rex-acp` (or `/home/peterk/.local/bin/ai-rex-acp`)
   - **Args:** (empty)
   - **Working directory:** your project directory
   - **Environment variables:**
     - `AI_REX_LITELLM__BASE_URL` = `http://127.0.0.1:4000`
     - `AI_REX_LITELLM__API_KEY` = `dummy`
     - `NO_COLOR` = `1`

IntelliJ will launch the process automatically and communicate via JSON-RPC.

### Quick ACP test (manual, not interactive)
```bash
printf '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n' | timeout 3 ai-rex-acp 2>&1 | head -5
```

## Other Issues Found and Fixed

### 1. Context Window Warning
- **Symptom:** "Model nemotron-ultra context size unknown (default 32k)"
- **Fix:** Added `agent.context_window: 131072` to `~/.config/ai-rex/config.yaml`
- The `models` section in YAML is not a recognized schema key; use `agent.context_window` instead.

### 2. Docker Guard Image Mismatch
- **Symptom:** "Unable to find image 'ai-rex-guard:latest' locally"
- **Cause:** Config defaulted to `ai-rex-guard:latest` but actual Docker image is `runtime/guard:latest`
- **Fix:** Set `docker_guard.image: "runtime/guard:latest"` in config

### 3. No pip / No venv
- Python environment has no pip or venv module
- Tests require `PYTHONPATH=vendor:.` and pytest from cache
- Workaround: use cached pytest at `/home/peterk/.cache/uv/archive-v0/*/bin/pytest`

### 4. kiko Status
- kiko-lite runs on `127.0.0.1:4000`
- Health check: `curl http://127.0.0.1:4000/health` → `{"status":"ok"}`
- Model `nemotron-ultra` responds correctly
- Red tray icon is a UI quirk, not a connectivity issue

## Files Modified
- `~/.config/ai-rex/config.yaml` — added context_window, docker_guard image
- `~/.local/bin/ai-rex` — wrapper script
- `~/.local/bin/ai-rex-acp` — ACP wrapper
- `~/.local/bin/rx` — alias for ai-rex

## Repo Location
- Source: `/home/peterk/Documents/Default Project/rex`
- Installed wrappers: `~/.local/bin/`
- Config: `~/.config/ai-rex/config.yaml`