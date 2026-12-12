# rex-wizard and the extended `rex doctor` (design, no code)

Date: 2026-12-12. Author: claude-opus-5-5 (design only). Priority: **after Christmas**. Personal project, MIT,
author Peter Kokosharov <peter.kokosharov@gmail.com>. Production code: Python standard library + `kikolib` +
`py-vision-free` only. Rules: reuse first, small steps, tests first, function <= 60 lines, file <= 500 lines.

Marks: **V** = checked in the tree on 2026-12-12; **A** = assumed, the step that depends on it checks it first.

## 0. Goal in one paragraph

`rex doctor` becomes the one read-only check of everything rex depends on (rex itself, config, backend, kiko,
security, hooks, sandbox auto bash, guard container, WSL), with a fix hint per row and the wizard page that fixes it.
`rex wizard` (product name rex-wizard) is a small py-vision-free text-UI app that changes what the doctor finds
wrong: (a) the model backend and the external kiko gateway (providers, models, key REFERENCES only) through kiko's
management API, (b) the security settings (permission mode, profile, hooks, the guard hook, sandbox auto bash under
the root-owned trust rule), (c) the sandbox (Docker or Podman guard container, or a locked-down WSL). The wizard
never sees, asks for, shows or stores a key value, and never runs `sudo`.

## 1. What exists (checked, V)

| Piece | Where | State |
|---|---|---|
| `rex doctor` | `ai_runtime_rex/cli/launch.py:167-189` `doctor_lines` | terminal, display, py-vision-free, `ai-rex --show-config` in a child, backend `/health` probe, modes. No security, guard, sandbox or kiko management checks |
| REPL `/doctor` | `runtime/repl_commands.py:322` `_cmd_doctor` | a second, different doctor: emoji lines, LiteLLM model list, `docker version`, `~/.kiko/kiko.db`. Drifted; to be replaced |
| Install check | `scripts/install_check.py` `probe`, `guard_status` (image inspect, old tags, build hint) | a third copy of the `/health` probe; guard image check worth reusing |
| Engine config (YAML) | `ai_runtime_rex/core/config/config.py` `Config.load`: `config.yaml` + `.env` + `AI_REX_*`; read-only (`yaml_lite` has no writer) | holds `hooks.*`, `permissions.*`, `docker_guard.*`, `workspace.trust` |
| System config folder | branch `feat/hook-caller-ctx` only: `core/config/sysconfig.py` (`/etc/ai-rex/config.yaml` wins on Linux when present), `Config.get(key, yaml=True)` | **not merged** into `refactor/ai-runtime-rex` or `rex-cli` (checked with `git merge-base`) |
| Install config (INI) | `ai_runtime_rex/runtime/rexconfig.py`: `<install>/rex.config`, `[backend]`, `[backend.NAME]` (`api_key_env` = a NAME), `[tools]`, `[permissions] allow_buffer_size`, `[agent]`; unknown and secret-looking keys refused | read by ai-rex; never written by any program except the installer's first copy |
| Sandbox auto bash | hookctx branch: `core/agent/sandbox_auto.py` (`detect_sandbox`, `parse_guard_argv`, `trusted_chain`, `trust_guard`, `bad_environment`, `rex_code_paths`), `core/agent/gate.py:240-281` `_pin_auto_bash`, `sandbox_auto_bash_status` | verdict exists, but only as one "why" string inside the gate |
| Guard engine | `core/guard/engine.py`: `engine_available`, `engine_problem`, `_machines` (podman machine list), `ensure_engine_ready` (STARTS a stopped machine) | reusable; doctor must use only the read-only parts |
| Container hints | `rexlib/rexlib/container` `detect_container` | hints only ("never use them for a security decision"); fine for a doctor info row |
| kiko management API | `kiko-src/docs/API-CONTRACT.md` (v1 + schema v13 backends/models/accounts/key_status) | complete; loopback only; bearer token from `KIKO_API_TOKEN` or `~/.kiko/api-token`; no endpoint ever returns a key value |
| kiko tray logic | `kiko-src/tray/tk/client.py` (HTTP client, `ApiError`, `Unreachable`, no redirects), `tray/tk/backendsview.py` (Tk-free rows, `ModelForm`, `backend_body`, `ALIAS`, `KINDS`, `PROFILES`) | Tk-free, tested in kiko; the reference UI is `backendsui.py` |
| kikolib | `kiko-src/gateway/kikolib/` (http, server, keystore, dotenv, tomlwrite, yaml_utils) | no management client, no YAML writer |
| py-vision-free 1.0.1 | `C:/private/py-vision-free/src/py_vision_free/` | has TabDialog/TabPage, Dialog, InputLine (validators), CheckBoxes, RadioButtons, ComboBox, ListBox/ListViewer/SortedListBox, Button, Label/StaticText/ParamText, RichView (+ `log_lines`, markdown), DiffView, Terminal/TextDevice, BusyIndicator, StatusLine segments, message_box/input_box, `Program.post`, `ask_from_thread`, `every`, help system, HeadlessTerminal, FakeClock. **Missing:** WizardDialog, TableView, ProgressBar, toast, log view, FileDialog/FolderDialog, Outline, ColorDialog |
| Installer | `scripts/install_ai_rex.py` | ships `ai_runtime_rex`, `runtime`, `runtimelib`, `rexlib`, kikolib, py_vision_free; **not** the `Dockerfile` or `guard/`, so an installed rex cannot build its guard image |

## 2. Decisions

### 2.1 The config story (one resolver, two files split by trust)

Facts: `rex.config` (INI) is shipped, read by `ai-rex`, holds backends and everyday settings. The YAML `config.yaml`
is the only place sandbox auto bash trusts (yaml-only keys, root-owned `/etc/ai-rex/config.yaml`, reviewed four
rounds). Moving either into the other is churn on reviewed security code or on a shipped format.

**Decision.** Keep both files, with one rule that says which key lives where, and one view that shows every value
with its origin:

| File | Purpose | Keys | Who writes it |
|---|---|---|---|
| `<install>/rex.config` (INI) | **settings**: what rex talks to and how it behaves | `[backend]`, `[backend.NAME]`, `[tools]`, `[permissions] allow_buffer_size`, `[agent]`; later `[wizard]` (kiko URL, token FILE path) | the user by hand, the wizard through a comment-keeping line editor (TUI plan item P12, reused) |
| `config.yaml` (YAML), user `~/.config/ai-rex/` or system `/etc/ai-rex/` (Linux, root-owned) | **policy**: what the agent may do | `permissions.mode`, `permissions.sandbox_auto_bash`, `permissions` rules, later the SM profile; `hooks.*`; `docker_guard.*`; `workspace.trust` | the wizard generates the whole file from its form (fixed schema, header "generated by rex wizard"), shows a diff, backs up the old one; hand edits stay possible |
| `<install>/rex-tui.config` | UI only (theme, keys) | as in the TUI design | `rex cli` |

Rules: a key in the wrong file is a load error that names the right file (both loaders already refuse unknown
keys). Key values are in neither file (both already refuse secret-shaped keys). `rex doctor` and `--show-config`
list every effective value with its origin (flag, env, rex.config, user YAML, system YAML, default) and every
`AI_REX_*` override, so nothing is silent. The `.env` file stays legacy-read-only; the wizard never writes it.

YAML writing: no writer exists, so the wizard has a small emitter for its own fixed schema (mappings, lists of
strings, booleans, double-quoted strings; about 80 lines). A test proves `yaml_lite.load(emit(x)) == x` for every
form state. The wizard does not edit foreign YAML in place: if the existing file has keys outside the wizard's
schema, the Review page shows them and keeps them verbatim in a "kept as written" block, or refuses with the key
names when they cannot be kept safely.

Cross-plan item (not an owner question): rex-cli plan C05 adds `REX_HOME/hooks.json`. To keep one policy place,
C05 should load user-level hooks from the policy YAML (or load `hooks.json` into the same `hooks` structure) and
sandbox auto bash keeps requiring that the guard hook comes from the trusted YAML file. Project `.ai-rex/hooks.json`
may only add hooks, as C05 already says.

### 2.2 Root and `/etc/ai-rex`: the wizard never runs sudo

**Decision.** The wizard refuses to run as root (POSIX euid 0: one line, exit 2; rex must not run as root either,
HOOKS.md trust rule). For the system folder it writes the generated files into a user staging folder
(`<state>/wizard/staged/etc-ai-rex/`), records their SHA-256 in `<state>/wizard/expected.json`, and shows one ready
block of commands for the user to run in a root shell, for example:

```
sudo install -d -m 755 -o root -g root /etc/ai-rex
sudo install -m 644 -o root -g root <state>/wizard/staged/etc-ai-rex/config.yaml /etc/ai-rex/config.yaml
sha256sum /etc/ai-rex/config.yaml    # must print 3f9a...e1 (the wizard shows the same value)
```

Then "Re-check" runs the doctor's auto-bash group, which also compares the installed file's hash with
`expected.json`. Reasons: elevating from a tool next to an agent defeats the trust rule; a password prompt inside a
TUI is credential handling; the staging folder is user-writable, so the hash check after `install` (on the
root-owned copy) catches a file changed in between. The same pattern serves the WSL recipe (`/etc/wsl.conf`,
sudoers) and the guard program folder (`/opt/guard`). `wsl --shutdown` on Windows is also shown, not run.

### 2.3 kiko: external, managed only through its API; U2 answer proposed

- The wizard is a client of kiko's management API (every action = one documented call; no new endpoint). kiko
  changes (providers, models, roles, key references, enable/ping) apply **immediately** in kiko, like the tray,
  and the page says so. Local file changes wait for the Review page. One sentence rule: "kiko = now, files = at
  Review".
- The management token is read from `KIKO_API_TOKEN` or the token file when a call is made, held in memory for the
  call, never displayed, never logged, never written. The wizard shows only the token file path, "present", and
  (POSIX) "mode 600 ok".
- Reuse: the Tk-free `tray/tk/client.py` and `tray/tk/backendsview.py` move into kikolib as `kikolib.mgmt` (one
  source; the tray imports it from there, rex gets it with the pinned kikolib wheel). Copying them into rex would
  give two sources; writing a third client is invention.

**U2 proposal ("may rex start/stop kiko").** Yes, with limits: rex (wizard and later the TUI) may start, stop and
restart kiko **only through the service manager kiko itself installs** (Linux `systemctl --user start|stop|restart
kiko-lite` with `KIKO_UNIT`, macOS `launchctl` for the user LaunchAgent, Windows the start command kiko's install
records, A), **only on an explicit button**, never automatically at rex start, never as a child process of rex (kiko
keeps its own lifetime and its own secrets), never by killing a pid. No service installed = the buttons are greyed
with the hint "install kiko's service (kiko install)". Managed backends inside kiko are started and stopped through
kiko's API (`/backends/{name}/start|stop`), as the tray does.

### 2.4 One doctor

`ai_runtime_rex/doctor/` is the one implementation: a list of `Check` records (group, name, status
ok/warn/error/info/skip, detail, fix hint, fix page). Front-ends: `rex doctor [--json] [--ping] [--group G]`, the
REPL `/doctor` (replaces `_cmd_doctor`), `install --check`, and the wizard's Welcome page. The three `/health`
probes become one. The doctor is read-only: it never starts a podman machine (uses `_machines` only, never
`ensure_engine_ready`), never builds, never writes, contacts only loopback kiko and the configured backend, and has
a time limit per check. Exit code 1 when an error row exists.

### 2.5 Auto bash verdict as data

`Gate._pin_auto_bash` returns one "why" string. Extract a pure `auto_bash_conditions(config) -> list[Condition]`
(name, ok, detail, path) in `sandbox_auto.py`; the gate keeps its behaviour by taking the first failing condition;
the doctor and the wizard show the whole list with ticks. No change to the security decision itself (a test runs
the existing auto-bash suite unchanged and compares gate verdict to the function on a matrix).

### 2.6 Where the wizard lives

Command `rex wizard` (a word in `launch.py`, like `doctor` and `sysinfo`); package `ai_runtime_rex/wizard/`. Pages
are built by functions that return a `Group`, so the later `rex cli` menu "Options > Setup" opens the same pages.
It refuses without a terminal ("rex wizard needs a terminal; use rex doctor"). It imports only the standard library,
`kikolib`, `py_vision_free` and the engine modules it reads (config loaders, `sandbox_auto`, `guard.engine`).

## 3. The wizard: windows and pages

One app window "rex setup". Left: a list of sections with a status mark from the doctor (`✓` ok, `!` warning, `✗`
error, `-` not used). Right: the selected page (hub = a `TabDialog`, exists). First run (no `rex.config` backend or
`rex wizard --first-run`): the same pages in a `WizardDialog` (Back / Next / Finish, missing widget V11). Status line:
`F1 Help  F5 Re-check  F10 Menu  Alt-X Quit`, a segment "3 changes pending" and the kiko dot.

| # | Page | Shows | Does | Validation | Writes |
|---|---|---|---|---|---|
| 0 | **Welcome / status** | doctor summary per group; each error/warning row with its fix hint and a "Go to page" button; paths in use (install folder, `rex.config`, policy YAML user/system, state, logs) | F5 re-check | - | nothing |
| 1 | **Backend** | backends from `rex.config` (name, provider, base_url, model, `api_key_env` NAME + "present in environment: yes/no"); which one is default; "kiko" or "other OpenAI-compatible" | add / edit / remove a backend, set default, Test (`/health`, `GET /v1/models`, configured model listed?) | name `[A-Za-z0-9_-]+`; URL http/https; `api_key_env` must be an env NAME and not value-shaped (reuse `rexconfig` rules); kiko URL must be loopback | `rex.config` (at Review) |
| 2 | **kiko providers** (only when the backend is kiko) | `GET /kiko/v1/backends` rows: name, kind, profile, base/port, managed, status, key present/missing | Add from catalogue / manual, Edit (changed fields only), Test, Start/Stop (managed), Delete (409 `in_use` -> ask, repeat with `models: disable`); kiko Start/Stop/Restart buttons per U2 | as the tray (`ALIAS`, `KINDS`, `PROFILES`); key field = reference only (`NAME`, `/<profile>/NAME`, `env:NAME`), checked with `GET /key_status` | kiko (immediately) |
| 3 | **kiko models** | `GET /kiko/v1/models`: alias, backend, roles, enabled, key present, last ping; problems from `GET /doctor` | Add (added disabled), Edit, Enable (pings first, up to 40 s, busy indicator), Ping, Roles, Key reference; **"Use as rex default model"** | alias regex; at least one role; key reference form | kiko (immediately); default model -> `rex.config` (at Review) |
| 4 | **Security** | permission mode in effect (guard / local / sandbox) and why; profile (read / write / exec, + network, + publish) once SM step 8 exists, greyed before; allow buffer size; workspace trust | choose mode, profile, opt-ins (publish opt-in says "always asks"), buffer size | combinations: local mode shows a warning row; `ci` profile has no bash | policy YAML (mode, profile, trust) and `rex.config` (`allow_buffer_size`) at Review |
| 5 | **Hooks and auto bash** | pre/post hooks (match, argv, timeout), `on_error`; auto bash: each condition of 2.5 with tick and failing path; Linux only (Windows/macOS: "auto bash: not available on this host", page read-only) | add/edit/remove hook; "guard hook" form with the two allowed argv shapes; toggle auto bash; target: user YAML or system `/etc/ai-rex` (staged + commands) | argv checked live with `parse_guard_argv`; auto bash needs `on_error: deny` and `match: "*"`; system target required for auto bash; warn when rex itself is not root-owned | policy YAML (user, or staged for `/etc`) at Review |
| 6 | **Sandbox** | choice: Docker guard / Podman guard / WSL locked-down / none (local tools); engine found, podman machine state, image `ai-rex-guard:latest` (or old tag), network mode, copy limits; `detect_sandbox()` verdict (container marker, WSL interop, sudo, drives mounted); `rexlib.container` hints labelled "hint" | engine choice; "Start podman machine" (user act); "Build guard image" (runs `<engine> build`, output in a `Terminal` view, cancel); network on/off (on = warning text from guard-docker.md); WSL: the recipe as a checklist, each item ticked from detection; on Windows lists distros (`wsl.exe -l -q`) | engine path exists; image tag form; network on needs an explicit confirm | policy YAML (`docker_guard.*`) at Review; WSL/root items as staged files + commands |
| 7 | **Review and write** | every pending file change as a diff (`DiffView`), staged `/etc` files with SHA-256, the command block, kiko changes already applied (list, for the record) | Write (atomic temp + rename, backup `NAME.bak-YYYYmmdd-HHMMSS`, POSIX mode 600 for user files), Copy commands, Discard; then re-runs the doctor | nothing written when any page is invalid; secret scan of every output (no value-shaped text) | the files |

Navigation: Tab/Shift-Tab inside a page, Alt+number or the left list between pages, Esc closes a dialog, Alt-X quits
(asks when changes are pending). Every action has a key and a menu item; mouse optional. Long calls (ping, test,
image build, kiko enable) run on a helper thread with `BusyIndicator`, post results with `Program.post`; the UI
thread is the only one touching views.

## 4. Doctor check list

Each row: status, detail (never a value), fix hint, fix page.

| Group | Checks | Fix page |
|---|---|---|
| **A rex** | version, Python >= 3.12, install folder and marker, write access to install and state folders, py-vision-free path loaded (vendored first), terminal/display (existing rows), rex installed root-owned (info; needed for auto bash) | - (hint text) |
| **B config** | `rex.config` path + origin, parse errors (file:line), policy YAML in use (user or `/etc/ai-rex`), `.env` read (legacy, warn), every `AI_REX_*` override with the key it hides, keys in the wrong file, secret-shaped keys refused, legacy `~/.config/runtime` | 1, 7 |
| **C backend** | default backend, base_url `/health`, `GET /v1/models` lists the configured model (with `--ping`: one 1-token request), `api_key_env` present in the environment (yes/no only) | 1 |
| **D kiko** | health colour (tray contract: ok/healthy green, other orange, none red), management API (401 = token refused + where the token is read from, 404/405 = not available), token file present + mode 600, `GET /kiko/v1/doctor` problems mapped 1:1 (`key_missing`, `ping_failed`, `never_pinged`, ...), service installed (for U2 buttons) | 2, 3 |
| **E security** | permission mode and where it came from, profile (after SM step 8), rule counts (allow/ask/deny), allow buffer size and fill, workspace trust, protected own paths, bash always asks (SM step 14) | 4 |
| **F hooks and auto bash** | hooks loaded (count, match, `on_error`), each hook program exists and is executable, optional `--probe-hooks` (sends a synthetic `pre_tool` payload for tool `doctor_probe`, expects an answer in time; off by default), auto bash: every condition of 2.5 with the failing path, installed `/etc` file hash vs `expected.json` | 5 |
| **G sandbox and guard** | engine configured and found, podman machine running (read-only), image present / old tag only / missing (+ build command), network mode (warn when on), copy limits, `detect_sandbox()` verdict with details, WSL interop/sudo/drives, container hints (info) | 6 |
| **H capabilities** (after SM step 9) | the registry table: capability, backend, binary, version, profiles, status | - |

Text output is grouped and sorted by severity; `--json` gives the same records (one schema, tested). The REPL
`/doctor` prints the same text.

## 5. py-vision-free widgets

Reuse (exist, V): `TabDialog`/`TabPage` (hub), `Dialog`, `InputLine` + validators + `History`, `CheckBoxes`,
`RadioButtons`, `ComboBox`, `ListViewer`/`ListBox` (tables as fixed-width formatted rows plus a header label, as
the tray's compact Models table does), `Button`, `Label`/`StaticText`/`ParamText`, `RichView` (doctor text,
`log_lines` colouring, help), `DiffView` (Review page), `Terminal` (image build output, bounded, follow-tail),
`BusyIndicator`, `StatusLine` segments (also the "toast": a segment text cleared by `every`), `message_box`,
`input_box`, help system, `HeadlessTerminal` + `FakeClock` for tests.

Missing and needed: **V11 WizardDialog** only (first-run mode): a `TabDialog` with the strip hidden, Back / Next /
Finish / Cancel, per-page `valid()`, "step 3 of 7", an async step that disables Next while a helper job runs. About
200 lines in py-vision-free with its own tests and tag. Turbo Vision has no wizard class, so nothing to port; the
behaviour follows the TUI design V11 text.

Missing and not needed now: TableView (V10; formatted ListViewer rows suffice; port later from the TUI design
spec, not from tvision, which has none), ProgressBar (V12; BusyIndicator + "12/40" text), toast (V15; status
segment), log view (V13; `Terminal`), FileDialog/FolderDialog (tvision `TFileDialog` is a large port; paths are
typed into `InputLine` with a check button and History), Outline, ColorDialog. The private toolkit is never used
(TUI plan D12).

## 6. Security of the wizard itself

1. No key value is ever asked for, shown, held, logged or written: there is no password field in the app. Key
   fields take a reference only; value-shaped text (known prefixes `sk-`, `AIza`, `xai-`, `gsk_`, ...; longer than
   64 characters; high entropy) is refused locally with a message that does not repeat it, and kiko refuses it
   again (400).
2. The kiko token: read per call, memory only, sent only to `/kiko/v1/*` on loopback, never to `/health`, never
   shown. Redirects are not followed (as the tray client).
3. Logs (`<state>/logs/wizard.log`): redaction filter on every handler; no request or response bodies; tested
   with a planted token and a planted key-shaped env var that must never appear in logs, screens (headless
   snapshot), JSON output or written files.
4. Written files: atomic, backup of the previous version, POSIX mode 600 for user files, secret scan before write.
   The wizard's own state (`expected.json`, pending plan) holds names, paths and hashes only.
5. No sudo, no root (2.2). No automatic start of anything: podman machine, image build, kiko start are buttons.
6. Runs only in a terminal; refuses `--json`/pipe use, so an agent's bash cannot drive it. An agent could still
   edit the user YAML through bash; that is what the root-owned `/etc/ai-rex` path and the trust rule are for, and
   the doctor says which file is in use.
7. The Hooks page states plainly that auto bash trusts the guard hook and that the real boundary is the system
   (HOOKS.md "Known limits"), and lists what the guard must deny.

## 7. Step plan (after Christmas)

Sizes: S <= ~150 lines (code + tests), M ~150-400, L ~400-700. Every step: tests first, one commit, suite green,
`AI models:` header + `AI-Models:` trailer, review by a different model. Preconditions: the `feat/hook-caller-ctx`
branch is merged (sysconfig, sandbox_auto); SM steps 5-8 are not needed except for the profile field (greyed until
then).

| # | Step | Size | Tests first | Done when |
|---|---|---|---|---|
| D1 | `auto_bash_conditions()` extracted from `Gate._pin_auto_bash` | S | matrix test: gate verdict == first failing condition; existing `test_sandbox_auto_bash`, `test_auto_trust` unchanged | the gate calls the function; suites green; no behaviour change |
| D2 | `ai_runtime_rex/doctor/` core: `Check`, runner, text and JSON render, exit code; groups A and B; one `/health` probe (launch.py and install_check.py use it) | M | golden text, JSON field list, planted secret never printed, timeout per check | `rex doctor` prints groups A-B; grep test finds one probe function |
| D3 | Groups C and D (backend, kiko) with a loopback fake server | M | contract cases: 200, 401, 404/405, no answer, `/doctor` problems mapping | rows match the tray colour contract; no token in any output |
| D4 | Groups E, F, G (security, hooks, auto bash, sandbox, guard; read-only engine calls with a fake runner) | M | podman stopped -> warning and NO start call; image old tag; WSL fixtures for `detect_sandbox` | every condition of 2.5 visible with its path |
| D5 | One entry: `rex doctor [--json] [--ping] [--group]`, REPL `/doctor` replaced, `install --check` uses it | S | REPL `/doctor` output == `rex doctor` text | `_cmd_doctor` gone; docs updated |
| W0 | py-vision-free: V11 `WizardDialog` (own pipeline, tag, re-vendor) | M | headless: Back/Next, `valid()` blocks Next, async step disables Next, Cancel | tagged release vendored into rex |
| W1 | `kikolib.mgmt`: tray `client.py` + `backendsview.py` moved into kikolib (kiko repo; tray imports it) | S-M | kiko's existing tray tests pass against the moved module; contract tests | rex imports `kikolib.mgmt`; one source |
| W2 | Writers: `rex.config` line editor (keeps comments; = TUI P12), policy YAML emitter, atomic write + backup + diff, staging + hash + command builder, no-root refusal | M | round-trip `yaml_lite.load(emit(x)) == x`; comments kept; secret-shaped keys refused; command block golden | nothing writes outside the documented paths (test with a temp HOME) |
| W3 | `rex wizard` skeleton: app, hub, Welcome page from the doctor with "Go to page", pending-change model, Review page with DiffView | M | headless: opens, re-check, Review shows a diff, Alt-X with pending changes asks | runs on Windows Terminal and a Linux terminal |
| W4 | Page 1 Backend | S-M | validation cases; Test against fake server | a new backend lands in `rex.config` with comments kept |
| W5 | Page 2 kiko providers (+ U2 buttons if the owner says yes) | M | fake kiko: add from catalogue, 409 `in_use` flow, test, start/stop managed | parity with the tray Providers window |
| W6 | Page 3 kiko models (+ "use as rex default") | M | enable pings first (fake 40 s with FakeClock), roles, key reference refusal of value-shaped text | parity with the tray Models tab |
| W7 | Page 4 Security | S | mode/profile combinations; profile greyed before SM step 8 | YAML written as shown in Review |
| W8 | Page 5 Hooks and auto bash (staged `/etc`, commands, hash re-check) | M | argv shapes accepted/refused as `parse_guard_argv`; hash mismatch shown | on a Linux box: commands run by hand, re-check says `sandbox auto bash: on` in a container/WSL fixture |
| W9a | Installer ships the guard image sources (`Dockerfile`, `guard/`) | S | install test lists the files | `rex wizard` can build the image from an install |
| W9 | Page 6 Sandbox (engine, machine, image build with log, network, WSL checklist) | M | fake runner: build output streamed, cancel; WSL fixtures | image built from the page; doctor group G green |
| W10 | First-run mode (WizardDialog over the same pages), help file, user guide section, STATUS rows | S-M | headless first-run path end to end with fakes | a new install reaches a green doctor through the wizard |
| W11 | Independent audit (Opus) + Haiku breaker on "no key value anywhere" and "never sudo/root"; tag | - | - | findings fixed or recorded |

Rough total: doctor ~1 200 lines, wizard ~2 800 lines (code + tests), py-vision-free ~300, kikolib move ~small.

## 8. Open questions for the owner (yes/no)

1. **U2:** may rex (wizard, later the TUI) start/stop/restart kiko through kiko's own service manager entry, only
   on an explicit button and never automatically (yes), or only connect to a running kiko (no)?
2. **Scope:** should the first wizard release reach full parity with the tray's Providers and Models windows, so
   the tray becomes optional (yes), or only Backend + "pick the default model" + doctor, providers later (no)?
3. **Order:** after Christmas, build the doctor and wizard before the rex-cli C-steps (yes), or after them (no)?

---

Sources (read 2026-12-12): rex `refactor/ai-runtime-rex` (9d20585): `docs/design/STATUS.md`,
`docs/design/2026-11-28-rex-architecture.md`, `docs/design/2026-12-04-security-manager-and-capabilities.md`,
`docs/design/2026-12-01-guard-copy-mode.md`, `docs/guard-docker.md`, `docs/design/2026-11-28-rex-tui.md`,
`docs/plans/2026-11-29-rex-tui-plan.md`, `docs/plans/2026-12-06-rex-cli.md`, `ai_runtime_rex/cli/launch.py`,
`runtime/repl_commands.py`, `runtime/setup.py`, `ai_runtime_rex/core/guard/engine.py`,
`ai_runtime_rex/core/config/{config,sources}.py`, `ai_runtime_rex/runtime/rexconfig.py`,
`scripts/install_ai_rex.py`, `scripts/install_check.py`, `rexlib/rexlib/container/__init__.py`; rex-hookctx
`feat/hook-caller-ctx` (7fe1e2f): `docs/HOOKS.md`, `ai_runtime_rex/core/config/{config,sysconfig,paths}.py`,
`ai_runtime_rex/core/agent/{sandbox_auto,gate}.py`; kiko-src: `docs/API-CONTRACT.md`,
`tray/tk/{backendsui,backendsview,client,launcher}.py`, `gateway/kikolib/`; py-vision-free 1.0.1 (7d02518):
`src/py_vision_free/widgets/__init__.py`, `widgets/tabs.py`, `widgets/terminal.py`, `app.py`, `CHANGELOG.md`.
