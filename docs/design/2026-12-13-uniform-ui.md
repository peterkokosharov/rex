<!--
SPDX-License-Identifier: MIT
Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-sonnet-5-5
-->
# One definition for every rex front-end (cli, ui, web)

Date: 2026-12-13. Status: **cli renders it (built, tested)**; ui and web: planned. Owner's rule: the three front-ends are
uniform "to the point of tears": same menus, same texts, same settings, same data.

## 1. The shared definition (all in `ai_runtime_rex/appkit`, stdlib only, no UI toolkit)

| file | what it holds | status |
|---|---|---|
| `modes.py` | `STATUS`, `PLANNED`, `ALIASES` (`auto` = `autodiscovery`), `label()`, `not_implemented_text()` | built; `cli/launch.py` re-exports it |
| `menus.py` | the whole menu tree as data: `SYSTEM` (About, Exit), `REX` (one item per mode except rt and cli, owner's order), Edit, Chat, Model, Kiko, Tools, Options, Window, Help; item ids, `~hotkey~` marks, shortcut reminders; `BUILT` ids; `unbuilt_text()`; `ABOUT_FIELDS`; `STATUS_FIELDS`; `menus(hide_unbuilt)` | built |
| `uiconfig.py` | the ONE reader of `rex.config`: backend, model, base URL (existing `[backend]` keys) and the `[ui]` section: `language`, `theme`, `hide_unbuilt`, `about_extra` | built |
| `sysinfo.py` | the one discovery engine: `snapshot(depth)`, `save()`, `refresh()`, `about_lines()`, `missing()`, `last_scans()`, `is_stale()`, `scrub()` | built |
| `inv_report.py` | text views: grouped report, `about_values()`, `about_lines()` | built |

There is no second config file: `[ui]` lives in `rex.config` (the engine parser `runtime/rexconfig.py` knows the section and its keys).

## 2. What each renderer must take from it

* **Menus:** build the bar from `menus.menus(ui_settings()["hide_unbuilt"])`. Never write a menu title, item text,
  hotkey or order in the front-end. Map item ids to the toolkit's own command numbers (cli: `app.COMMANDS`).
* **Rex menu items:** `doctor`, `sysinfo`, `autodiscovery`, `help` run and show their text (cli: a scrollable window; the
  text comes from the same functions as the commands, see `cli/actions.py`); every other id answers
  `menus.unbuilt_text(id)` (the PLANNED text of the mode, else "<item>: not implemented yet").
* **About:** the rows `menus.ABOUT_FIELDS` with the values of `inv_report.about_values(...)` (`sysinfo.about_lines()` does both:
  a quick pass that also updates the inventory).
* **Status line:** the segments `menus.STATUS_FIELDS`; model and backend from `uiconfig.ui_settings()`.
* **Settings:** Options > Settings shows `ui_settings()` read-only ("editing is not implemented yet").
* **Language and theme:** `ui_settings()["language"]` (default: the detected user language of the last inventory scan) and `["theme"]`.
* **Data:** machine, tools, containers, user language and environment come from `sysinfo.snapshot/refresh`; a front-end never
  probes on its own. The user environment is per run: sysinfo shows the current one live, auto saves the last seen one.

## 3. Tests

* now: `tests/test_rex_auto.py::test_cli_menus_equal_the_appkit_definition` (rendered cli menus == `menus.MENUS`),
  `test_rex_menu_is_every_mode_but_rt_and_cli`, `test_every_rex_menu_item_dispatches`, `test_no_menu_literals_are_left_in_the_cli`.
* planned, when the branches meet: **web menus == cli menus**: the web server serves `menus.menus(...)` as JSON; a test compares
  the JSON the browser receives with the cli's rendered rows (same ids, texts, order) and with the appkit definition. The same
  test for `rex ui`. Plus: the web About box lines == `sysinfo.about_lines()`.

## 4. Open

* Window-menu ids (tile, cascade, ...) are desktop-window commands: web may hide them; the definition keeps them so the tree stays one.
* The status-line segment widths and the colour theme names beyond `classic` are cli-specific until `rex ui` and `rex web` define theirs.
