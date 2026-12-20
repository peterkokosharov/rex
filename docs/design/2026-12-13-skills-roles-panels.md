<!--
SPDX-License-Identifier: MIT
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
-->
# Skills and Roles panels (browser, editor, AI assist) for every rex front-end

Date: 2026-12-13. Status: **design only, nothing built**. Builds on
[uniform UI](2026-12-13-uniform-ui.md) (one definition in `ai_runtime_rex/appkit`), [rex TUI](2026-11-28-rex-tui.md)
section 1.13 (this design replaces its "Skills" half; the "Profiles" half stays), the
[sub-agents plan](2026-11-30-subagents-plan.md) (role files) and the plug-in host contract (skills and agent files).

Goal: two panels, **Tools > Skills...** and **Tools > Roles...**, the same in `rex cli`, `rex web` and `rex ui`.
Each has (1) a browser, (2) an editor with validation, (3) an **AI** button that explains, lists risks and proposes a
diff. Nothing is ever written without the normal approval card.

## 0. What exists today and what does not (checked 2026-12-13)

| part | state |
|---|---|
| Panels, panel definition, AI assist, undo store | **not implemented yet** |
| Tools > Skills... / Tools > Roles... menu items | **not implemented yet** (Tools has only Shell, Allow buffer) |
| Role files, role loader, `roles.py` | **not implemented yet** (sub-agents step 1 not started; only `extras/orchestrator/policy.py` `RolePolicy`, a different shape) |
| Plug-in source for skills/roles in rex | **not implemented yet**: rex has no plug-in host adapter and does not import the host |
| Skill enable/disable ("skill filter") | **not implemented yet** (TUI design section 5 lists it as engine work) |
| A user-initiated (not model) write through the gate | **not implemented yet**: the gate only sees model tool calls |
| Skill validation beyond "description present" | **not implemented yet** (`load_skill_folder` skips a skill without description; name defaults to the folder) |
| `rex web`, `rex ui` rendering of appkit | planned (web has its own design and build day) |
| Skill discovery | built: `core/skills/__init__.py` `search_roots` = `~/.config/ai-rex/skills`, `skills.paths`, `<ws>/.ai-rex/skills` (+ legacy `.rex/skills`, trust-gated), built-ins last |
| Unified diff for an edit | built: `core/tools/edit.py` `make_diff` |
| Permission card | built: `core/agent/gate.py` `PermissionRequest`; cli permission box; web cards designed |
| Plug-in host side | built (separate package): manifest `skills`/`agents` fields, `skills.render` (deterministic), `files_written` in the state record, folder pin (SHA-256) |

## 1. Data model

### 1.1 One entry per skill or role

```python
@dataclass(frozen=True)
class Entry:                  # appkit/catalog.py
    kind: str                 # "skill" | "role"
    name: str
    description: str
    source: str               # "user" | "project" | "plugin:<name>" | "built-in"
    path: Path                # SKILL.md or <role>.md
    enabled: bool
    model: str = ""           # roles only: class (small/large) or model id
    status: str = "ok"        # ok | invalid | untrusted | shadowed | modified | overridden
    editable: bool = False
    why_readonly: str = ""    # shown in the editor title and as the reason of a refused action
    problems: tuple[Problem, ...] = ()
```

### 1.2 Roots and precedence: **user > project > plug-in > built-in**

| source | skills | roles | editable |
|---|---|---|---|
| user | `~/.config/ai-rex/skills/<name>/SKILL.md` (+ `skills.paths`) | `~/.config/ai-rex/roles/<name>.md` | yes |
| project | `<ws>/.ai-rex/skills/<name>/` | `<ws>/.ai-rex/roles/<name>.md` | yes, only in a trusted workspace; else view only, status `untrusted` |
| plug-in | `~/.config/ai-rex/plugin-skills/<plugin>-<s>/` | `~/.config/ai-rex/plugin-roles/<plugin>-<a>.md` | no (see 5.2) |
| built-in | `core/skills/builtin/` | `extras/subagents/roles/` (when built) | no |

* First hit by name wins; lower hits stay in the list with status `shadowed`, the winner shows `overridden` when it
  hides a plug-in or built-in entry. No merging.
* User above project is deliberate: a repository can never replace the user's own skill or role.
* **Change to existing plans:** skills today put `skills.paths` between user and project (kept: it counts as user);
  the sub-agents plan said project > user for roles. Both move to this one order (open question 3).
* The plug-in roots are separate folders so the source is known without parsing. They are the `skills_dir` and
  `agents_dir` of the rex adapter's runtime. The host already prefixes names (`<plugin>-<s>`) and appends a marker
  line, so a plug-in entry never collides with a user entry by accident; a user file of the same name is a deliberate
  override.

### 1.3 Enabled / disabled

Stored as name lists in `rex.config`: `[skills] disabled = a, b` and `[roles] disabled = c`. Disabled skills leave
the system-prompt index; disabled roles cannot be spawned. Built-in and plug-in entries can be disabled, never deleted.
The engine reads the same keys (the "skill filter"). Writing `rex.config` is new (open question 2).

## 2. The shared panel definition (`appkit/panels.py`, data only)

```python
@dataclass(frozen=True)
class Column:  id: str; title: str; width: int          # width = cli chars; web/ui use it as a ratio
@dataclass(frozen=True)
class Action:  id: str; text: str; key: str; needs: str  # text with ~hotkey~; needs: "" | "selection" | "editable"
@dataclass(frozen=True)
class Panel:   id: str; title: str; kind: str; columns: tuple[Column, ...]; actions: tuple[Action, ...]
```

| panel | columns (in order) |
|---|---|
| `skills` "Skills" | On, Name, Source, Status, Description |
| `roles` "Roles" | On, Name, Source, Model, Access, Status, Description |

Actions, both panels, same ids, texts and keys everywhere:

| id | text | key | needs | does |
|---|---|---|---|---|
| `open` | `~O~pen` | Enter | selection | editor (read-only when not editable) |
| `toggle` | `~T~oggle on/off` | Space | selection | enabled flag (approval card on the config write) |
| `ai` | `~A~I...` | Ctrl-A | selection | AI assist (section 4) |
| `new` | `~N~ew...` | Ins | - | new user or project entry from a template |
| `copy` | `~C~opy to user` | F5 | selection | copy a plug-in/built-in/project entry into the user root (override) |
| `delete` | `~D~elete` | Del | editable | user/project only; approval card; kept in the undo store |
| `undo` | `~U~ndo last save` | Ctrl-Z | - | restore the newest undo item (approval card) |
| `reload` | `~R~eload` | F9 | - | rescan the roots |
| `close` | `Close` | Esc | - | |

Rules (as for menus): a front-end never writes a column title, action text, key or order of its own; it maps ids to
its own commands. Filter field above the list (type to filter by name/description) in every front-end. A row with
`problems` shows `invalid` and the first problem in the status line. Web serves `panels.PANELS` as JSON; a test
compares it with the cli's rendered panel (same as the menus test).

## 3. The three parts

**Browser.** The table above, sorted by name, grouped by nothing. Status colours use theme roles (normal, warning,
error), not literal colours. The detail line under the table: full path, source, why read-only, number of problems.

**Editor.** One text editor on the whole file (frontmatter + body), a problems list below (line, field, message),
validated on every pause (300 ms) and on save. Title: `<name> - <source> - read-only: <reason>` when not editable.
Save is refused while there is an error (warnings allowed). Save = approval card with the diff (section 5.3). For
plug-in and built-in entries the editor is view only and offers **Copy to user**.

**AI.** A side window (cli: a second window; web: a right-hand pane; ui: a dock) with three buttons: **Explain**,
**Risks**, **Propose change...** (asks for one line: what to change). Section 4.

## 4. AI assist flow

1. **What is sent, and only this:** a fixed instruction text (`appkit/assist.py`, in the repo, versioned), the schema
   of the kind (section 6, as text), the locally computed risk facts (4.2), the selected file's text in a fenced block
   marked as data, and the user's one-line request. **Never:** other files, the skill's extra files, `rex.config`,
   environment, keys, the chat transcript, paths outside the entry's folder (the path is sent as `<root>/<name>`).
2. **Secret check before sending:** a local pattern check (key/token/password shapes, private-key blocks, long
   high-entropy strings). A hit stops the send and shows the lines; the user must remove them first. No override.
3. **Model and call:** the current chat model, one request, **no tools offered** (`offer_tools` off, `tool_choice`
   none), not added to the chat history, Esc stops it. Cost shows in the status line as for chat.
4. **Prompt shape** (assistant answers in this order): `## What it does` (plain words, 3-8 lines), `## Risks` (each
   risk fact explained + anything else it sees, highest first), `## Proposed change` (only for Propose change: one
   fenced `diff` block, unified, against the sent text, or the line `no change needed`).
5. **Diff handling:** rex parses the one diff block, applies it to an in-memory copy (strict: context must match, else
   "the proposal does not apply; ask again"), validates the result, and shows a preview: the coloured diff + the
   problems of the new text. Buttons: **Apply** (only if editable and no errors), **Open in editor** (puts the new text
   in the editor unsaved), **Discard**.
6. **Apply** goes through the same save path as a manual save: approval card, undo item. The model never writes.
7. Model text goes into the view as plain text (web: `textContent`; hidden/bidi characters shown as `<U+XXXX>`), the
   same rule as permission cards.

### 4.2 Risk facts (local, no model; also shown without AI)

Roles: `access: write`; `bash` or `fileops` in `tools`; `spawn` non-empty; `model` outside the allowed set; no `deny`;
budget fields missing (unbounded share of the parent); `context: project`. Skills: body mentions shell commands or
`{{run}}` (plug-in action table present: its `risk` column, `outward` rows); extra files that are scripts; size near
the cap. Both: `untrusted`, `modified`, `shadowed`.

## 5. Permissions

### 5.1 Who may edit what

| source | view | edit/delete | toggle | copy to user |
|---|---|---|---|---|
| user | yes | yes | yes | - |
| project, trusted workspace | yes | yes | yes | yes |
| project, untrusted | yes | no (reason: "workspace not trusted") | no | yes |
| plug-in | yes | **no** | yes | yes |
| built-in | yes | no | yes | yes |

Plus the gate: every write is an `Action` checked by the security manager like a tool call; a deny rule on the path
wins (the panel shows the rule). In guard/copy mode the write goes to the host config folder, not the copy volume,
and only from the front-end process, never from the engine child.

### 5.2 Plug-in files

* Never edited in place: the host deletes exactly its `files_written` at remove and re-renders them at upgrade, so an
  in-place edit would be lost silently. A plug-in that wants users to adapt a skill says so in its description; the
  user takes **Copy to user** and the copy wins by precedence. The manifest has no "editable" field today and the
  strict parser refuses unknown fields; adding one needs a contract revision (open question 1).
* **Tamper check:** for each plug-in entry rex (a) checks that the installed code folder's pin equals the `pin` in the
  host state record and (b) re-renders the file with the host's `skills.render` from that code and compares bytes.
  A mismatch = status `modified`: the entry is shown in red, **not loaded** for the model, and offers **Restore**
  (re-render, approval card) or **Copy to user**. Without the host package installed, plug-in rows are absent and
  the panel says so. Later (upstream, optional): a per-file SHA-256 in `files_written` makes (b) cheaper.

### 5.3 Approval card for panel writes

Same card as an edit tool call: tool `panel-save` (or `panel-delete`, `panel-config`), folder, why ("user saved
skill X" / "AI proposal accepted for role Y"), unified diff (`make_diff`). Buttons: Allow once, Deny. No "always"
for panel writes. No default button, 400 ms grace, Esc = Deny (the cli and web card rules).

### 5.4 Undo

Before each write the old bytes (or "did not exist") go to `~/.config/ai-rex/state/panel-undo/<utc>-<kind>-<name>`
with a one-line JSON record (path, source, reason). Last 50 kept. **Undo last save** restores through an approval
card. Delete of a skill folder stores the whole folder (size cap 1 MiB, else delete is refused with the reason).

## 6. Validation rules (`appkit/validate.py`, pure, one function per kind, returns `Problem(line, field, msg, level)`)

Both kinds: UTF-8; frontmatter opens on line 1 with `---` and closes; `key: value` lines only; no duplicate keys;
`name` required and `[a-z][a-z0-9-]{0,63}`; `description` required, one line after folding, <= 200 chars;
file <= 200 KiB; body not empty (warning).

Skills: file is `SKILL.md`; `name` == folder name (plug-in: `<plugin>-<s>`, as the host renders it); relative links in
the body point to files in the folder (warning); unknown frontmatter keys are a warning (Claude-style keys allowed).

Roles: file `<name>.md` with `name` == file stem; required `name`, `description`, `model`, `tools`, `access`;
`access` in `read | write`; `tools` = names only, no globs, each a known tool (warning if unknown); `model` a class or
an id from `subagents.models`; `deny` / `ask` parse with the permissions rule parser; `allow` is an error (roles only
narrow); `spawn` names existing roles, never itself; budgets are positive numbers; `context` in
`minimal | project`; optional `done_when` (default for a brief that has none). Validation of existing files only
warns in the browser; the editor refuses to save with errors.

## 7. Menu placement

`appkit/menus.py` Tools menu becomes: `~S~hell`, `~A~llow buffer`, separator, `S~k~ills...` (`skills`),
`~R~oles...` (`roles`), `~P~rofiles...` (`profiles`, the other half of TUI 1.13). New ids are not in `BUILT` until
their step lands, so they answer "not implemented yet" (or hide with `[ui] hide_unbuilt = yes`). Slash commands
`/skills` and `/roles` open the same panels.

## 8. Step plan for a writer (one step = one commit, tests first, functions <= 60 lines, files <= 500)

| # | step | tests first | done when |
|---|---|---|---|
| 1 | menu ids `skills`, `roles`, `profiles` in `menus.py` (unbuilt) | menus parity test extended; dispatch test answers "not implemented yet" | cli shows them; tests green |
| 2 | `appkit/catalog.py` skills: existing roots + source label + shadowed/overridden | fixture roots in tmp: precedence, trust gate, shadowing | rows match fixtures |
| 3 | `appkit/validate.py` skills | one test per rule, line numbers | all rules covered |
| 4 | `appkit/panels.py` definition | columns/actions/keys unique; ids stable; JSON round trip | definition frozen |
| 5 | cli browser, read-only (`open` = view) | rendered rows == catalog; columns == definition | owner opens Tools > Skills |
| 6 | enable/disable: `[skills] disabled` in rexconfig + engine skill filter + config write via card | disabled skill not in the index; card shown; unknown-key check still strict | toggle survives restart |
| 7 | user-write path through the gate + approval card + undo store | deny rule blocks; card has diff; undo restores; no "always" | editor saves a user skill |
| 8 | editor with live validation; Copy to user; New; Delete | save refused on error; copy shadows; delete kept in undo | all actions live in cli |
| 9 | roles: needs sub-agents step 1 (`roles.py`) in the order of 1.2; catalog + validate for roles | as 2-3 for roles | Roles panel = Skills panel |
| 10 | plug-in roots: rex adapter runtime dirs; tamper check (optional host import) | fixture plug-in: ok, edited byte -> `modified` + not loaded, restore | modified file detected |
| 11 | `appkit/assist.py`: prompt builder, secret check, diff parse/apply (pure) | prompt contains only file + schema + facts; secret refuses; bad diff refused | scripted model test green |
| 12 | AI window in cli (Explain, Risks, Propose) | fake model end to end: preview, Apply -> card | owner test script passes |
| 13 | web renders `panels.PANELS` (and ui later) | web JSON == cli rows == definition | parity test green |

Each step ends with its STATUS.md row and the TUI manual text in the same commit.

## 9. Open questions for the owner

1. Plug-in skills and roles are never edited in place; the user copies them ("Copy to user") and the copy wins.
   OK? (yes/no; recommended yes)
2. May the panels write `rex.config` (enable/disable lists), with an approval card each time? (yes/no; recommended
   yes; no means a separate small state file, against the "one config file" rule)
3. One order for skills and roles: user > project > plug-in > built-in (the sub-agents plan said project first for
   roles). OK? (yes/no; recommended yes)
4. AI answers: 1) separate window, not in the chat history (recommended) 2) also copied into the chat.
5. Order of work: skills panel first (steps 1-8), roles after sub-agents step 1. OK? (yes/no)

## Sources

* `ai_runtime_rex/appkit/menus.py`, `uiconfig.py` (rex-wt-cli worktree, read 2026-12-13)
* `docs/design/2026-12-13-uniform-ui.md` (uncommitted draft in the worktree, read 2026-12-13)
* `docs/design/2026-11-28-rex-tui.md` sections 1.13, 5 (read 2026-12-13)
* `docs/design/2026-11-30-subagents-plan.md` role file format and search order (read 2026-12-13)
* `ai_runtime_rex/core/skills/__init__.py`, `core/profiles/__init__.py`, `core/tools/edit.py`, `core/agent/gate.py`,
  `extras/orchestrator/policy.py` (read 2026-12-13)
* rex web design `2026-12-12-rex-web.md` sections D3, 4 (separate worktree, read-only, read 2026-12-13)
* plug-in host package: `README.md`, `skills.py`, `manifest.py`, `pin.py`, `state.py` (separate repository,
  read-only, read 2026-12-13)
* `docs/design/STATUS.md` (read 2026-12-13)
