<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# rex TUI: implementation plan

Date: 2026-11-29. Branch `refactor/ai-runtime-rex`. Status: **plan, no step started.**

What is built: the `rex` TUI of [design/2026-11-28-rex-tui.md](../design/2026-11-28-rex-tui.md) (read its section
"Changes 2026-11-29" first). This plan orders the work into small green steps; each step is **one agent job** with
a "done when", its tests and a size. Order: engine event API first, then a minimal streaming chat window, the
permission dialog, the status line, then panels.

## Starting point (checked 2026-11-29)

- Engine: the cleanup is done ([2026-11-29-cleanup-plan.md](2026-11-29-cleanup-plan.md), steps 1-15 and the smells
  pass). `ai_runtime_rex.api.Agent` gives `run`, `stream(events=True)` with `token`, `tool_start`, `tool_end`,
  `final`, `error`, `interrupt`, `reset`, `close`, an `asker` and an `llm_client` argument; no signal handler, quiet
  loop, no history file. Missing for the TUI: `context`, `permission`, `notice` events, a model switch, context
  usage and status as data. `lib_runtime_rex` does not exist yet.
- Toolkit: the toolkit repository `main` (commit b240a02) has every MVP widget (V1-V8 of the design): `TranscriptView`,
  `MarkdownStream`, `StatusLine.set_segment`, `BusyIndicator`, `PromptMemo`, `Program.ask_from_thread`,
  `post_once`, `Dialog(input_grace_ms=)`, `build_permission_box`, `testing.FakeClock`, headless terminal. Missing:
  `KeyMap`, `TableView`, `WizardDialog`, `ProgressBar`, toast, log view, completion popup, DiffView hunk marks. Not
  vendored into rex yet; no release tag.
- **Toolkit split (owner decision 2026-11-29):** these widgets now live in the public package **py_vision_free**
  (distribution `py-vision-free`, MIT, repository `C:\private\py-vision-free`, version 0.9.0, not yet on PyPI). The
  private toolkit repository keeps only a private extension package (file/folder/colour dialogs, money field, touch widgets,
  validators) and imports py_vision_free. **rex takes widgets only from py_vision_free, never from the private extension package
  or the old private toolkit** (decision D12; design: the toolkit split design).
- Guards in rex: `tests/test_code_shape.py` (file <= 500 lines, function <= 60, <= 7 parameters; ALLOWED list may
  only shrink), `tests/test_layering.py`, `tests/test_public_api.py`, `tests/test_mypy_typed_modules.py`.

## Rules for every step

- One step = one agent job = one commit (or a short series) on `refactor/ai-runtime-rex`. Local commits only,
  trailer `AI-Models: <model id>`; never push, pull or fetch.
- Production code: Python standard library only (plus the vendored, unmodified `kikolib` and `py_vision_free`). Tests
  and dev tools may use the `.venv-test` packages.
- Code shape: every new function <= 60 lines, file <= 500 lines, <= 7 parameters (group the rest in a dataclass);
  **no new entry** in the code-shape ALLOWED list; new `cli/` modules are mypy-strict from their first commit (not
  added to the `ignore_errors` list).
- Ratchet tests: code shape, layering (with the `cli` rules from step T1 on), public API snapshot (changed only
  deliberately, in the step that changes the API, with the reason in the commit message), mypy list (may only
  shrink).
- **Characterisation before refactor:** a step that changes existing engine code first commits tests that pin the
  current behaviour (green on the old code), then changes the code with those tests unchanged.
- Behaviour tests only (no tests of getters, dataclasses or constants). UI tests run headless (py_vision_free
  `HeadlessTerminal`) with fake models; no test needs a network, a key or a running kiko.
- After each step run the **full** suite under a timeout:
  `.venv-test/Scripts/python.exe -m pytest -q -p no:cacheprovider < /dev/null`; totals must not drop.
- Terminals: everything must work in Windows Terminal, conhost, Linux terminal emulators, the Linux text console
  (`TERM=linux`) and IDE terminals (IntelliJ, VS Code). Each UI step adds snapshots at 100 x 30, 80 x 25 and under
  the `linux` profile (16 colours, ASCII glyphs, no mouse); real-terminal checks are the manual matrix (step T14).
- Docs in the same commit as the change: `docs/AI-REX-AGENT-API.md` for engine API changes, README / `docs/INDEX.md`
  / `docs/USAGE.md` when something user-visible appears, this plan's step marked DONE with a short result.
- After each step a review by a different model; before the MVP is called done, an independent Opus audit.

## Technical decisions taken (not owner questions)

| # | Decision | Reason |
|---|---|---|
| D1 | rex is built on today's `ai_runtime_rex.api.Agent`, not after `lib_runtime_rex` (now named `rexlib`) exists | all MVP needs are small additions to `api.Agent` (E2-E5); `controllers/engine.py` is the only file that changes later (rexlib step S11, where the agent tier is still 0.x) |
| D2 | The engine's event names are canonical: `token`, `tool_start`, `tool_end`, `permission`, `permission_done`, `context`, `notice`, `final`, `error` | they are the JSONL wire format the C++ TUI, the Qt GUI and the web front-end already parse; `TODO-WEB-UI.md`'s generic names map 1:1 (`tool_call` = `tool_start`, `tool_result` = `tool_end`, `permission_request` = `permission`, `end` = `final` / `error`) |
| D3 | `permission_done{id, decision}` is a new in-process event; the JSONL wire format is not changed | the transcript must show the outcome (`allowed once`, `denied`) on the tool line; JSONL clients already know the decision because they send it |
| D4 | `AgentEvent` gets one optional `data: dict` field for the new kinds; existing fields keep their meaning | additive; old consumers keep working |
| D5 | Settings: rex reads `<install>/rex.config` through `rexconfig` / `envconfig` (same precedence as `ai-rex`) and never writes it in the MVP; rex-only values go to `<install>/rex-tui.config` (`configparser`, atomic temp + rename) | one resolver, no second truth; `rex.config` is a commented hand-edited file that `configparser` would strip |
| D6 | The vendored `py_vision_free` is put **first** on `sys.path` by `cli/main.py` | a hash-pinned copy is pointless if another installed `py_vision_free` shadows it; `--doctor` prints the loaded path |
| D7 | Out of the MVP: `/shell` and `!cmd` (needs a run path without permission and an output entry), `/allow list` (needs the buffer contents as data), deny-with-reason (needs an engine answer type) | each needs engine work that is not on the MVP path; they come with the panels (P3, P11) |
| D8 | No `KeyMap` class in the MVP: rex keeps its key table in `cli/keymap.py` and checks clashes with `menu.key_conflicts` | one app needs it today; it moves to py-vision-free when a second app does |
| D9 | One turn worker thread per turn, all helper threads daemon; the UI thread is the only one touching views | py_vision_free's model; a stuck worker cannot keep the process alive |
| D10 | MVP workspace = process cwd (C7 still open) | two workspaces in one process wait for architecture step 9 |
| D12 | Widgets come only from the public `py_vision_free` (MIT); the private extension package and the old private toolkit are never imported, vendored or installed; the layering test forbids both names in rex | owner decision 2026-11-29: the rex TUI and a console demo build on the public toolkit only; the private package stays private |
| D11 | UI tests live in `tests/cli/` with shared fakes in `tests/cli/fakes.py` | keeps the 100+ engine test files apart |

## Size legend

S = up to ~150 lines (code + tests), M = ~150-400, L = ~400-700 (split before starting if larger). Vendored files
are not counted.

## Part A - engine event API (engine code, rex repo)

### E1. Characterisation of the in-process stream (tests only) - S

Pin what `api.Agent.stream(events=True)` and `Session.stream` do today, on a scripted fake LLM: event order for a
plain answer, for one tool call (`tool_start`, `tool_end`, `final`), for an LLM error (`error`), for an early `break`
(the loop is interrupted, the worker ends); the asker is called on the engine's worker thread; `on_context` is called
by the loop after a turn (but nothing reaches the stream). Extend `tests/test_ai_rex_cli_api.py` or add
`tests/test_stream_characterisation.py`.
**Done when:** green on the current code; a throw-away rename of one event kind makes it fail (checked once).

### E2. `context`, `permission`, `permission_done` events - M

`Session` forwards `on_context` into the stream as `AgentEvent("context", data=status)`. `Session` wraps the given
asker (or the default deny) in a small event asker: it emits `permission` (the `PermissionRequest` fields in
`data`) before asking and `permission_done` (`id`, `decision`) after. `AgentEvent.data` added (D4). JSONL bridge
untouched. `docs/AI-REX-AGENT-API.md`: event table and the D2 mapping.
**Done when:** with a fake LLM that requests a `bash` call needing a question, the stream holds `permission` then
`permission_done` before that call's `tool_end`, for allow and for deny; a `context` event follows each `final`; E1
tests updated only where E2 changes behaviour, and green; public API snapshot updated deliberately.

### E3. `notice` events instead of stderr text (loop and gate) - M

New `LoopOptions.on_notice(severity, text)`; default None keeps today's stderr output. `AgentLoop._note`, the
compaction note and the interrupt note, the instruction warnings, and `gate.attach_allow_buffer`'s two warnings go
to it when set. `Session` forwards them as `AgentEvent("notice", text, data={"severity": ...})`; `api.Agent` sets it.
Hooks, MCP tool, guard and trust prints stay (architecture step 6).
**Done when:** characterisation first (stderr text of the REPL and one-shot for these notes pinned; the cleanup step
10 golden stays unchanged); `api.Agent` with an allow buffer that cannot open writes nothing to stderr (captured)
and yields a `notice`; layering ALLOWED list does not grow.

### E4. `Agent.set_model()` and `Agent.context_usage()` - S

Move the body of the JSONL bridge's `_handle_model` (config value, `llm.default_model`, context recompute) into one
engine function used by both the bridge and `api.Agent.set_model(name) -> dict`; `context_usage()` returns the
loop's context report (used, limit, percent, model, source).
**Done when:** the JSONL model tests are unchanged and green (characterisation: add one that pins `model_ok` +
`context` output first if missing); `set_model` changes the model of the next request on a fake LLM;
`context_usage` matches the `context` event; public API snapshot updated deliberately.

### E5. `Agent.status()` - S

A plain dict for the status line and the doctor: model, backend base URL (never a key), tools mode (local / guard),
resolved shell (name and path, from `shellsetup`), allow buffer entries and size (or None), `max_steps`.
**Done when:** test with a fake LLM and a temp install folder; a test sets a key variable to a sentinel value and
asserts it appears nowhere in `status()`.

**Gate A:** full suite green, review by a different model, commit. The engine now offers every MVP event.

## Part B - minimal TUI (MVP)

### T0. Vendor py_vision_free - M

Source of the copy, in this order: (1) a **release tag** `vX.Y.Z` of py-vision-free (the PyPI release of that tag is
the same code); (2) until the first release exists, a **local checkout** of `C:\private\py-vision-free` at a clean
commit on `main`. Never the private toolkit repository, never the private extension package, never the old private toolkit.
`scripts/vendor_py_vision_free.py SRC_CHECKOUT` copies `src/py_vision_free` (the whole package, nothing else), refuses
a dirty checkout and a tree whose `pyproject.toml` name is not `py-vision-free`, and writes
`vendor/py_vision_free/VENDORED.txt` (source: tag or commit, date, version from `__version__`), `SHA256SUMS` and the
upstream `LICENSE` and `NOTICE.md` next to the package (MIT terms travel with the copy).
`tests/test_vendor_py_vision_free.py` (pattern of `test_vendor_kikolib.py`): every file matches `SHA256SUMS`, no extra
files, `LICENSE` and `NOTICE.md` present, and no file under `vendor/` names the private extension package or the old private toolkit.
`vendor/` stays outside code shape, layering and mypy. Wheel and zip carry the folder. When the first tag is cut,
re-vendor from it and record the tag (a one-line change in `VENDORED.txt` if the commit is the same).
**Done when:** the integrity test is green and fails on a one-byte change; `python -I` from a built zip can import
`py_vision_free` from `vendor/`; `ai-rex --help` does not import `py_vision_free` (checked in `sys.modules`); the
layering test fails on a deliberate import of the private extension package in a `cli/` module (checked once).

### T1. `rex` skeleton - M

`ai_runtime_rex/cli/{__init__,main,app,paths}.py`, launchers `rex` / `rex.cmd` next to `ai-rex`, entry point
`rex = ai_runtime_rex.cli.main:main`. `main` puts the vendored py_vision_free first (D6), refuses without a terminal
("rex needs a terminal; use ai-rex for pipes and scripts", exit 2), opens an empty `RexApp`: menu bar with the MVP
shape (later items greyed), status line, Alt-X quits. `tests/test_layering.py` gains the `cli` rules of design 4.1.
**Done when:** headless tests open and quit at 100 x 30, 80 x 25 and under the `linux` profile; `rex < /dev/null`
prints the line and exits 2; `import ai_runtime_rex.cli` imports no engine module; a deliberate bad import in a
view fails the layering test (checked once).

### T2. Settings - M

`cli/settings.py`: engine values through `rexconfig` / `envconfig` (read-only), rex-only values from
`rex-tui.config` (theme, colours, glyphs, mouse, kiko URL and token file, last model) with atomic save; secret-looking
keys refused; flags `--backend`, `-m`, `--theme`, `--colors`, `--glyphs`, `--no-mouse`, `--kiko external|off`.
**Done when:** a precedence table test gives the same backend, model and URL as `ai-rex --show-config` for the same
flags, environment and files; an interrupted save leaves the old file intact; a key-like entry is refused without
echoing its value.

### T3. Engine adapter and fakes - S

`cli/controllers/engine.py` builds `api.Agent` from the settings (`tools="all"`, asker passed in). `tests/cli/fakes.py`:
`FakeLLM` (scripted tokens, tool calls, pauses; injected through `llm_client`) and `FakeAgent` (emits events
directly, for pure UI tests).
**Done when:** a real `api.Agent` over `FakeLLM` streams through the adapter in a test; only `engine.py` imports
`ai_runtime_rex.api` (layering).

### T4. AgentController - M

`cli/controllers/agent.py`: one turn worker per turn reading `stream(events=True)`, a buffer drained on the UI
thread through `post_once`, `stop()` (interrupt; pending question answered deny), one queued message while busy, a
worker exception turned into an `error` event.
**Done when:** `token_flood_one_frame_per_turn` (10 000 tokens, flushes <= loop turns, no text lost),
`stop_keeps_partial_text`, `queued_message_sent_after_turn`, `worker_crash_becomes_error_entry`; py_vision_free's
thread check is on and no view is touched off the UI thread.

### T5. Chat window that streams - M

`cli/views/chat.py` and `views/prompt.py`: `TranscriptView` + titled divider + `PromptMemo` (Enter sends, Ctrl+J
new line, history Up/Down); `you` / `rex` entries with the streaming markdown renderer; `notice` and `error` entries;
follow-tail and "new below".
**Done when:** `chat_streams_tokens_into_open_entry`; an end-to-end headless test types a prompt and sees the
`FakeLLM` answer through the real `api.Agent`; snapshots `snapshot_main_window_100x30`, `snapshot_main_80x25`,
`snapshot_main_linux_console_ascii`.

### T6. Tool entries - S

Collapsed tool line (`▸ name summary … running`, then `✓`/`✗`, duration measured at receipt, short result
summary), expand / collapse (Enter, Space, click, Ctrl+T for all), body capped at 200 lines / 64 KB with
"… N more lines".
**Done when:** `tool_entry_collapses_and_expands`, `tool_entry_shows_ok_error_and_duration`, the cap test.

### T7. Permission dialog (command) - M

`cli/controllers/asker.py` `TuiAsker`: `app.ask_from_thread(build, cancel=turn_cancel)`. `cli/dialogs/permission.py`:
Deny first and focused, Allow once, Always, Always for `<folder>` only when `remember_folder` is set; no default
button; 400 ms input grace; the "remembers" line; detail in a read-only RichView. The tool line shows `? asking`, then
the outcome from `permission_done`.
**Done when:** `permission_dialog_answers_map_to_engine` (each button gives the exact engine string),
`permission_folder_button_only_when_offered`, `permission_ignores_typeahead_enter`,
`stop_while_asking_denies_and_closes_dialog`; end to end through the real gate: a `FakeLLM` asks to run a command
that would create a sentinel file, Deny is pressed, the file does not exist.

### T8. Permission dialog (edit = diff review) - S

Same rules, a large dialog with `DiffView` (unified / side-by-side, F7/F8 hunks) when the request detail is a diff
(edit tool, new file against empty).
**Done when:** an edit request shows its hunks and navigates them; Esc = Deny; snapshots at 100 x 30 and 80 x 25.

### T9. Status line - S

`cli/views/status.py` on `StatusLine.set_segment`: state (`idle`, `BusyIndicator` with seconds and output tokens,
`asking`, `stopping`, `queued 1`), `ctx N%` (colours at 80 / 95 %), model, shell, allow buffer `ab n/size`, kiko
(shows `off` until T10); words always next to colours; drop order at narrow widths.
**Done when:** `status_ctx_colours_at_80_and_95`, `status_drops_segments_by_priority_at_80`, a mono-theme
snapshot where every state is readable without colour.

### T10. kiko health - S

`cli/controllers/kiko.py` `HealthMonitor`: `GET /health` every 3 s on a daemon thread, posts only on change; states
by the tray contract (ok green, other answer orange, no answer red, 401 orange "token refused", 404/405 green
"management API not available", mode off grey). `FakeKiko` fixture on port 0.
**Done when:** `kiko_dot_follows_health_contract` for each case; up/down/up flapping posts exactly the changes; the
monitor stops within 1 s on quit.

### T11. Model switch - M

`cli/dialogs/model_picker.py` (F2, `/model`): rows from `GET /kiko/v1/models` or `GET /v1/models` on a helper
thread (`cli/controllers/jobs.py`), filter, disabled models greyed; "Use" calls `Agent.set_model` and saves the
model in `rex-tui.config`; "this chat only" does not save; `/model NAME` without the dialog.
**Done when:** `model_picker_switches_and_saves`, endpoint down shows one line (no traceback), the ctx segment is
recomputed after a switch.

### T12. Menu bar, slash commands, help - M

`cli/commands.py`: one `CommandSpec` table generates menu items, status hints, `/help` and help topics. MVP
commands: `/model`, `/models`, `/reset`, `/context`, `/clear`, `/help`, `/exit` (D7 for the rest).
`cli/help/rex.en.help.txt`: main window, permission dialog, keys, commands.
**Done when:** `tests/cli/test_help_commands.py` (every command has a help topic and a menu entry; every REPL
command name of `runtime/repl_commands.py` is in the table or has a written reason); `menu.key_conflicts` finds no
clash.

### T13. Stop, quit, crashes, stray output - M

Esc / Ctrl+C (copy when there is a selection, else stop), a second stop shows the "waiting for the model" hint,
Alt-X while busy asks, then stop, join at most 3 s, `agent.close()`; `sys.stderr` goes to `<install>/logs/rex.log`
(rotating 2 x 1 MB) while the UI runs; a UI-thread crash restores the terminal, logs the traceback and prints one
line.
**Done when:** `quit_while_busy_asks_then_stops`, `stray_stderr_goes_to_log` (an engine `print` to stderr during a
turn never reaches the screen buffer), POSIX pty smoke (`stty -a` equal before and after, also after a forced
exception; skipped on Windows).

### T14. `rex --doctor` and the terminal checklist - S

`rex --doctor` prints rex and Python versions, terminal kind, colour depth, glyph profile, loaded `py_vision_free` path and version,
backend URL, kiko health, shell, and the `AI_REX_*` variables that override `rex.config` (exit 1 on an error row).
`docs/manual-tests/rex-tui-terminals.md`: the checklist of design 8.4 for Windows Terminal (PowerShell, Git Bash),
conhost, IntelliJ and VS Code terminals, a Linux terminal emulator, the Linux text console.
**Done when:** the doctor test passes without a terminal and shows no secret; the checklist is linked from
`docs/INDEX.md`; one pass on Windows recorded with screenshots.

### T15. Packaging - M

Launchers in the Windows zip (`packaging/app.toml`) and the deb (TUI package `rex-tui`, as decided in the
architecture), `vendor/py_vision_free` in wheel and zip; README "what works" and USAGE updated; start time and idle RAM
recorded in the README (lightweight-tools rule).
**Done when:** a test builds the zip and runs `rex --doctor` from the unpacked folder (exit 0); the deb build lists
`rex`; README numbers measured, not guessed.

**MVP gate:** full rex suite and py-vision-free suite green; manual terminal matrix passed; the owner's own command run
end to end on a real project; independent Opus audit of everything since the start of Part A; commit. A release tag
only through the usual release procedure.

## Part C - panels (after the MVP; each step planned in detail when it starts)

| Step | What | Needs | Size |
|---|---|---|---|
| P1 | V10 `TableView` in py-vision-free (its own pipeline and tests), then re-vendor | - | L (py-vision-free) + S |
| P2 | Settings `TabDialog`: effective values of every tab (read-only for rex.config values), editable rex-tui.config tabs (General, Appearance, Kiko) | - | M |
| P3 | Allow buffer manager (`/allow list`, remove, clear, size) | engine: buffer contents as data on `Agent` (S) | M |
| P4 | Kiko models panel: list, ping, on/off with ping (P4a); roles, key ref (P4b) | P1, V15 toast in py-vision-free | M + M |
| P5 | Doctor window and kiko logs | V13 log view in py-vision-free | M |
| P6 | Export/Import wizard | V11 wizard, V12 progress bar in py-vision-free | L |
| P7 | Sessions window (list, resume, export, delete) | engine: `SessionStore` wired into `Agent` (M) | M |
| P8 | MCP servers panel | engine: server states and tool lists as data (S) | M |
| P9 | Profiles and skills | engine: skill filter (S-M) | M |
| P10 | Slash completion popup | V14 in py-vision-free | M |
| P11 | `/shell`, `!cmd`, deny with a reason | engine: user command run path, answer with reason (M) | M |
| P12 | Comment-keeping editor for `rex.config` values (Settings writes) | - | M |

Phase 4 of the design (per-hunk review, undo, fork, `/compact`, several workspaces, `--connect`) is not planned here.

**Relation to rexlib (scope cut 2026-11-29).** rexlib 1.0 is core + gateway only
([design](../design/2026-11-29-rexlib-1.0.md), section 0); its Track 1 runs beside E2-E5 and does not touch
`core/agent`, `runtime/embed.py` or `api.py`. The shipping of this MVP is the gate for the deferred rexlib items:
`rexlib.proxy` and its chat page, cheapest-capable routing, the Qt desktop app and the web app. None of them is
started before the MVP ships.

Rough total: Part A about 900 lines, Part B about 4 000 lines (code + tests), at the owner's human pace one
reviewed step at a time.

## Open questions for the owner

Only scope and priority; everything technical above is decided.

1. **kiko Start / Stop from rex.** May rex start and stop the kiko program as a child process, as the tray does
   (yes), or only connect to a kiko that is already running (no; Start / Stop stay greyed)?
2. **Priority.** Build the rex TUI MVP now, after E1-E5 (yes), or first the library phases of the architecture
   (steps 3-14, needed for the ERP copilot) and the TUI after them (no)?
3. **Toolkit release.** Answered by the toolkit split (2026-11-29): rex vendors py_vision_free from a release tag;
   until the first tag exists, from a clean local commit of py-vision-free, re-vendored from the tag later (T0).
4. **Terminal matrix scope for the MVP.** Windows and Linux terminals only (1), or also macOS Terminal and the
   FreeBSD consoles, which need those machines (2)?

---

Sources (read 2026-11-29): rex at commit 8f3e951: `docs/design/2026-11-28-rex-tui.md`,
`docs/design/2026-11-28-rex-architecture.md`, `docs/TODO-WEB-UI.md`, `docs/plans/2026-11-29-cleanup-plan.md`,
`ai_runtime_rex/api.py`, `ai_runtime_rex/runtime/{embed,rexconfig}.py`, `ai_runtime_rex/core/agent/{loop,policy,
gate,context_status}.py`, `ai_runtime_rex/core/cli/jsonl_bridge.py`, `runtime/repl_commands.py`,
`tests/test_code_shape.py`, `tests/test_doc_links.py`. The toolkit at commit b240a02 (before the split; read again
2026-11-29: the toolkit split design, py-vision-free at commit e581a6c): the toolkit sources (widgets
package exports, `app.py`, `widgets/{transcript,markdown,menu,msgbox,prompt,busy}.py`), `docs/FULL-PORT-PLAN.md`,
`docs/port-log.md`, `CHANGELOG.md`.
