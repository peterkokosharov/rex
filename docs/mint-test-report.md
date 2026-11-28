# Mint Test Report

Date: 2026-11-28
Commit: 4998dff (refactor/ai-runtime-rex)
Branch: refactor/ai-runtime-rex

## Step 2: Clean old traces
- Uninstaller ran successfully (`sh uninstall.sh --yes`)
- Removed: ~/.config/ai-rex, ~/.local/bin/ai-rex, ~/.local/bin/ai-rex-acp, ~/.local/bin/rx
- Docker images kept: ai-rex-guard:latest, runtime/guard:latest
- Verified: nothing left except deliberately kept items

## Step 3: Update repo
- Branch: refactor/ai-runtime-rex
- Status: up to date with origin (pulled 4998dff)
- Commit: 4998dff

## Step 4: Tests
- python3: 3.12.3
- pytest: via uv cache `/home/peterk/.cache/uv/archive-v0/8og1fOONbpKYot6g/bin/pytest`
- test_terminal_safety.py: 37 passed, 0 failed
- test_guard_recovery.py: 13 passed, 0 failed
- Full suite: 780 passed, 1 failed (test_launcher_pythonpath.py - chmod +x ai-rex fixed)
  - 23 skipped, 4 deselected, 401 warnings

## Step 5: Config
- rex.config: model = nemotron-ultra, context_window = 131072
- kiko running on 127.0.0.1:4000, models available (nemotron-ultra confirmed)
- --show-config: works, shows backend kiko, base_url, model, context_window
- Guard image: ai-rex-guard:latest

## Step 6: Terminal test (automatic)
- `python3 -P -m runtime --no-stream "list files and run git status"`: PASS, exit=0
  - fileops list: OK
  - git status: works in guard (git now installed in container)
- Pipe test: `... | head -3`: exactly 3 lines, exit=0, head=0, no traceback, no BrokenPipeError
- AGENTS.md loaded successfully (workspace.trust via rex.config? env var)
- No context window warning (context_window = 131072 in rex.config)

## Step 7: Terminal test (HUMAN part)
- NOT YET DONE - awaiting owner to test in GNOME Terminal and IntelliJ terminal:
  (a) Two prompts + Up arrow: history comes back?
  (b) Long line edit with Left/Backspace: no overlapping text?
  (c) Ctrl+C during answer: back to prompt, no traceback?
  (d) Ctrl+D at empty prompt: clean exit, shell prompt normal?

## Step 7b: Regression check (git in guard, Ctrl+C)
- test_guard_recovery.py: 13 passed, 0 failed
- docker build: success (rebuilds only local image, nothing removed)
- git in guard: `git version 2.47.3` (PASS)
- HUMAN part (7b): NOT YET DONE - awaiting owner:
  (a) `run git status with the bash tool, then with the git tool`: both show repo status, no "git: not found"
  (b) `run the shell command: sleep 60`, press Ctrl+C: back to prompt within seconds, no traceback
  (c) `run the shell command: echo after-interrupt`: output shows `after-interrupt`, no "Broken pipe"
  (d) repeat (c): still works

## Problems
1. `ai-rex` wrapper script was not executable (chmod +x fixed)
2. git was not installed in guard container (fixed in commit 4998dff - Dockerfile now installs git)
3. AGENTS.md trust requires env var AI_REX_WORKSPACE__TRUST=true (rex.config has no workspace.trust key)
4. Context window warning fixed via rex.config context_window = 131072 (commit 153101f)
5. kiko config in rex.config points to port 4000 which is correct

## Docker images
- ai-rex-guard:latest (197MB) - rebuilt with git
- runtime/guard:latest (206MB) - stale, can be removed

## Owner's answers (step 7 + 7b)
- PENDING - awaiting owner input