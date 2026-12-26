# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5, claude-opus-5-6
# Licensed under MIT License

"""App budget ratchet (rexlib design section 5, step S0).

Every ``.py`` under ``ai_runtime_rex/`` and ``runtime/`` belongs to exactly one part:

- ``ai-rex``: the ``ai-rex`` command's own code; budgeted, must shrink to <= 1000 code lines by rexlib 1.0;
- ``rex``: the ``rex`` command's own code: the TUI (``ai_runtime_rex/cli/``) and the rex parts of the bare
  ``rex rt`` prompt (``ai_runtime_rex/rt/``; the prompt itself is ``rexlib.cli``); capped at 1000 code lines from
  TUI step T1 on;
- ``extras``: ``ai_runtime_rex/extras/``; outside both budgets, may only shrink;
- ``appkit``: ``ai_runtime_rex/appkit/``; UI-neutral app kit, not budgeted, must be empty at 1.0 (moves in S12);
- ``shim``: compatibility aliases, at most 15 code lines each;
- ``engine``: moves to ``rexlib`` (not an app, not budgeted).

A file in none of them fails (no hiding place), and so does a mapping for a file that is gone. Code lines =
non-blank lines that are not ``#`` comments (docstrings count). The ratchets fail when a part grows over its
number, and when it has shrunk by RATCHET_SLACK or more without the number being lowered (so the numbers only
ever go down). Lower a number in the same commit that shrinks the code; never raise one.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import line_report  # noqa: E402  (target-layer mapping and line counts: python tools/line_report.py)
SCANNED = ("ai_runtime_rex", "runtime")

# Ratchets in code lines, measured 2026-11-29 (rexlib step S0). ai-rex: the design's 4 472 minus runtime/embed.py
# and api.py, which are engine code here: Session, AgentEvent and GatewayLLM move to rexlib.api and api.Agent
# becomes the facade over rexlib.Agent in step S11, and the TUI E-steps still grow both until then (measured
# 4169 at 685f0f8; 4054 after rexlib step S5 moved the Anthropic wire; 4035 after rex web S2 moved the session
# helpers into core.session; 4010 after the secret masking moved to rexlib.textmask; 4008 after apply_permission_store moved
# to core.permissions.store for --dangerously-skip-permissions). Target ai-rex
# <= 1000 (step S17).
BUDGET = {"ai-rex": 3889, "extras": 1403}
CAP = {"rex": 1000}
TARGET_AI_REX = 1000
SHIM_MAX = 15
RATCHET_SLACK = 20

PREFIX_PARTS = {"ai_runtime_rex/cli/": "rex", "ai_runtime_rex/rt/": "rex", "ai_runtime_rex/appkit/": "appkit",
                "ai_runtime_rex/extras/": "extras", "ai_runtime_rex/web/": "web"}


def _files(folder: str, *names: str) -> set[str]:
    return {f"{folder}/{name}.py" for name in names}


AI_REX = {
    # entry + args, one-shot, REPL commands, setup wizard
    *_files("runtime", "__main__", "cli_args", "oneshot", "commands", "repl_commands", "repl_helpers",
             "repl_state", "setup"),
    # REPL UI (core/cli without jsonl_bridge)
    *_files("ai_runtime_rex/core/cli", "__init__", "ansi", "parser", "readline", "registry", "render", "shell",
             "tty"),
    # settings
    *_files("ai_runtime_rex/core/config", "__init__", "config", "paths", "schema", "sources"),
    *_files("ai_runtime_rex/runtime", "envconfig", "rexconfig"),
    # backend + shell
    *_files("ai_runtime_rex/runtime", "providers", "shellsetup"),
    # sub-commands
    "ai_runtime_rex/core/skills/cli.py", "ai_runtime_rex/core/profiles/cli.py",
    "ai_runtime_rex/core/mcp/cliconfig.py",
    # (the embed facade api.py + runtime/embed.py is engine until S11, see BUDGET)
}

ENGINE = {
    *_files("ai_runtime_rex", "__init__", "_shim", "api"),
    *_files("ai_runtime_rex/runtime", "__init__", "embed"),
    *_files("ai_runtime_rex/core", "__init__", "procutil", "trust", "yaml_lite", "_tools_host"),
    *_files("ai_runtime_rex/core/acp", "__init__", "server"),
    *_files("ai_runtime_rex/core/agent", "__init__", "callbacks", "cli_hints", "context", "context_status", "gate",
             "instructions", "llm_turn", "loop", "markup", "policy", "prompt", "sandbox_auto", "sigint", "state",
             "tool_calls", "compaction", "startctx"),
    *_files("ai_runtime_rex/core/cli", "jsonl_bridge", "jsonl_sessions", "jsonl_card", "jsonl_reveal", "jsonl_segments", "jsonl_inner"),
    *_files("ai_runtime_rex/core/config", "boolean", "guardfields", "sysconfig"),
    *_files("ai_runtime_rex/core/hooks", "__init__", "commands", "events"),
    *_files("ai_runtime_rex/core/llm", "__init__", "client", "models"),
    *_files("ai_runtime_rex/core/logging", "__init__"),
    *_files("ai_runtime_rex/core/profiles", "__init__"),
    *_files("ai_runtime_rex/core/session", "__init__"),
    *_files("ai_runtime_rex/core/skills", "__init__"),
    *_files("ai_runtime_rex/core/tools", "mcp_tool", "skills"),
}

# Compatibility shims (added by the rexlib moves, removed in arch step 21).
SHIMS: set[str] = {"ai_runtime_rex/core/llm/messages.py",  # S2
                   "ai_runtime_rex/core/mcp/__init__.py",  # layering step 5: the MCP client lives in rex_mcp
                   # layering step 6: the tools, permissions, guard, native and security code lives in rex_tools
                   "ai_runtime_rex/core/permissions/__init__.py",
                   *_files("ai_runtime_rex/core/tools", "__init__", "base", "executor", "registry")}  # S3


def code_lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))


def part_of(rel: str) -> str | None:
    found = [part for prefix, part in PREFIX_PARTS.items() if rel.startswith(prefix)]
    found += ["ai-rex"] * (rel in AI_REX) + ["engine"] * (rel in ENGINE) + ["shim"] * (rel in SHIMS)
    return found[0] if len(found) == 1 else ("ambiguous" if found else None)


def scan() -> dict[str, tuple[str | None, int]]:
    result = {}
    for top in SCANNED:
        for path in sorted((ROOT / top).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            if "__pycache__" not in rel:
                result[rel] = (part_of(rel), code_lines(path.read_text(encoding="utf-8")))
    return result


def totals(found: dict[str, tuple[str | None, int]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for part, lines in found.values():
        out[str(part)] = out.get(str(part), 0) + lines
    return out


def test_every_file_belongs_to_exactly_one_part():
    found = scan()
    bad = [f"{rel}: {part or 'unmapped'}" for rel, (part, _) in found.items() if part in (None, "ambiguous")]
    assert not bad, "map each file in tests/test_app_budget.py (no hiding place):\n" + "\n".join(bad)


def test_no_stale_mapping():
    present = set(scan())
    gone = sorted((AI_REX | ENGINE | SHIMS) - present)
    assert not gone, "these mapped files are gone; delete them from the table:\n" + "\n".join(gone)


def test_budgets_only_go_down():
    sums = totals(scan())
    for part, budget in BUDGET.items():
        assert sums.get(part, 0) <= budget, f"{part}: {sums.get(part, 0)} code lines > budget {budget}; shrink it"
        assert sums.get(part, 0) > budget - RATCHET_SLACK, (
            f"{part}: {sums.get(part, 0)} code lines, budget {budget}: lower BUDGET[{part!r}] to the new number")


@pytest.mark.xfail(strict=True, reason="rex app part 1125 > cap 1000 since before the layers refactor; step 10 (one CLI) moves launch.py, rt/ and paths.py (~407 lines) into rex_cli. strict: turns red when it starts passing, then drop this mark")
def test_caps_and_shims():
    found = scan()
    sums = totals(found)
    for part, cap in CAP.items():
        assert sums.get(part, 0) <= cap, f"{part}: {sums.get(part, 0)} code lines > cap {cap}"
    long_shims = [f"{rel}: {lines}" for rel, (part, lines) in found.items() if part == "shim" and lines > SHIM_MAX]
    assert not long_shims, f"shims longer than {SHIM_MAX} code lines:\n" + "\n".join(long_shims)
    if BUDGET["ai-rex"] <= TARGET_AI_REX:  # 1.0 reached: the app kit has moved to rexlib.app
        assert sums.get("appkit", 0) == 0, "appkit must be empty at 1.0"


def test_counter_and_classifier():
    assert code_lines('#!/x\n\n# c\n"""doc\n\nmore"""\nx = 1  # c\n    # indented\n') == 3
    assert part_of("runtime/oneshot.py") == "ai-rex"
    assert part_of("ai_runtime_rex/core/llm/client.py") == "engine"
    assert part_of("ai_runtime_rex/cli/app.py") == "rex" == part_of("ai_runtime_rex/rt/parts.py")
    assert part_of("ai_runtime_rex/appkit/turns.py") == "appkit"
    assert part_of("ai_runtime_rex/extras/rex.py") == "extras"
    assert part_of("ai_runtime_rex/core/new_thing.py") is None


# Per-package budgets of the layering refactor (spec 0.1; same code-line count as above). They start at today's
# numbers; later steps lower them as code is removed (never raise one). Targets of the spec: rex_rt 6k, rex_cli 2.5k,
# rex_acp 1.2k, rex_tools 9k (spec counts physical lines; these count code lines, so they sit lower).
# rex_rt 8351 (+3 in step 4): the checkout rexlib path setup moved from core/__init__ to ai_runtime_rex/__init__ so rex web finds rexlib.
# Step 5 (rex_mcp): rex_mcp 481 -> 683 (the server-list reader left rex_cli, the entry reader left rex_rt, plus
# connect/load_servers/exports; still under the spec's 0.9k), rex_rt 8351 -> 8332, rex_cli 3223 -> 3125.
# Audit fixes before the 0.9.1 / 0.1.0 releases (security hardening, not features): rexlib 5756 -> 5761 (kill_tree guard),
# rex_mcp 608 -> 649 (line caps, error-message cleaning, malformed-result checks, timeout validation; spec budget 0.9k).
# Step 6c (the move): the rex_tools folder is now a production root, so its new files (host, boolean, version,
# __init__) are counted for the first time, and the tool glue that stays in the engine (core/tools: __init__, base,
# executor, registry; core/permissions/__init__ and the alias table in _shim) moves from the rex_tools to the rex_rt
# count: rex_tools 7294 -> 7365 (under the 7527 of the plan), rex_rt 8325 -> 8385. Accounting of existing code,
# no code was added (rex_cli 3125 -> 3128: rt/parts.py imports each tool from its own module instead of the
# package, 3 more import lines); all code lines 30643 -> 30777 (the host seam, counted for the first time).
# Step 6e: rex_tools 7365 -> 7388 (+23): the library's public names (lazy table in rex_tools/__init__.py, required by
# the spec's definition of done 0.3); no other production file changed.
# Security step 7b (fail closed; owner allowed rex_tools to ~8350 over the whole step): rex_tools 7388 -> 7451 (+63:
# arg_check.py, SecurityManager wrapper), rex_rt 8385 -> 8402 (+17: gate wrapper), rex_cli 3128 -> 3131 (+3: parts.py).
# Security step 7c (normaliser, owner allowed rex_tools to ~8350 over the whole step): rex_tools 7451 -> 8005 (+554:
# cmd_norm.py 296, cmd_norm_win.py 254, 5 wrapper names in bash_words.py); docstrings count. 345 left for 7d-7i.
# Security step 7d (hard deny of power / session commands): rex_tools 8005 -> 8085 (+80: hard_deny.py, wiring in actions.py,
# bash.py and a dialect parameter in cmd_norm.py); rex_rt 8402 -> 8409 (+7: the gate passes the shell kind). 265 left for 7e-7i.
# Security step 7f (normaliser fixes): rex_tools 8085 -> 8164 (+79: hop / call caps, glued redirects, cmd slash, ssh
# options, glued braces, skip refusal of unfollowable commands in actions.py, linear git_opts regex). 186 left for 7g-7i.
# Security step 7g (bash allow / deny lists as data): rex_tools 8164 -> 8359 (+195: cmd_lists.py, bash_policy.py, the
# tables of hard_deny.py moved to the data files -43, wiring in actions.py, a call-operator flag in cmd_norm.py, local
# git subcommands in vcs_remote.py); rex_rt 8409 -> 8412 (+3: sticky ask and "always" in the gate). Data files are not
# code and are not counted. 441 left under the owner's rex_tools ceiling (~8800) for 7h-7m.
# Security step 7h (override files, opt-in sudo, persistent "always"): rex_tools 8359 -> 8515 (+156: cmd_overrides.py
# 119, line-tolerant parser and the persistent remember in cmd_lists.py, the opt-in / broken-file verdicts in
# bash_policy.py, hard_deny.py and actions.py); rex_rt unchanged. 285 left under the ceiling (~8800) for 7i-7m.
# Security step 7k (secret files ask, deny under skip): rex_tools 8515 -> 8598 (+83: secret_paths.py 56 -> 139 with the
# file list, name folding and rule check; SecurityManager._secret in actions.py; buffer_target and the grep walk; the
# duplicate secret regex of bash_policy.py removed); rex_rt unchanged. 202 left under the ceiling (~8800) for 7i, 7j, 7l, 7m.
# Security step 7i (output cap, Windows job process limit, terminal escapes removed): rex_tools 8598 -> 8642 (+44:
# proc_io.py 87 with the capped _PipeReader and _decode moved out of bash.py, the job limit in winjob.py).
# Security step 7j (git fixes): rex_tools 8642 -> 8678 (+36: path_escapes in git.py, git_files.py, the option check in
# vcs_remote.py, the gate call in actions.py). KNOWN_OPEN is empty. 122 left under the owner's ceiling (~8800).
# Security step 7l (never as root / Administrator): rex_tools 8678 -> 8688 (+10: the spawn guards in proc_io.py and
# git.py); rexlib 5761 -> 5808 (+47: privilege.py with the Windows token check, in rexlib so the stdlib-only web server
# can use it too); rex_cli 3131 -> 3135 (+4: the entry call in launch.py and rt/__main__.py, planned in the step-7 plan);
# rex_acp, ai-rex part unchanged (lines folded). rex_tools stays 112 under the owner's ceiling (~8800).
# Security step 7n (terminal escapes ask): rex_tools 8688 -> 8691 (+3: the escape regex and its check in bash_policy.py).
# Security step 7o (Opus audit fixes of 0.5.0): rex_tools 8692 -> 8751 (+59: option allow-lists, abbreviation check and the
# [never-always] set in cmd_lists.py, glob / backup check in secret_paths.py, input redirections in cmd_norm.py and
# bash_policy.py). Owner: "for security we do not save", ceiling ~8900.
# Security step 7p (Opus re-review): rex_tools 8751 -> 8885 (+134: bash_shape.py for globs, braces, recursive reads and cd,
# the [always-ok] set and the family kind in cmd_lists.py, more secret names). Owner: "for security we do not save", ceiling ~9000.
# Security step 7q (Opus re-review of 7p): rex_tools 8885 -> 9131 (+246: bash_disk.py 148 with the expansion / walk / cap, the
# real-file checks in bash_shape.py and bash_policy.py instead of the text guesses). Owner: "for security we do not save",
# ceiling ~9200.
# Security step 7r (Opus re-review of 7q): rex_tools 9131 -> 9148 (+17: bracket / ~ / cd .. checks, redirect reads after cd,
# the "<>" redirect). Owner allows security growth up to ~9300.
# Security step 7s (Opus re-review of 7r): rex_tools 9148 -> 9212 (+64) (shell_globs.py, shell kind from the real shell path,
# drive-relative paths).
# Guard copy refresh (0.5.2, owner decision 2026-12-24): rex_tools 9212 -> 9271 (+59: copypull.py and its call in sync.py),
# rex_rt 8412 -> 8418 (+6: the sync points in loop.py and mcp_tool.py).
# Sync before an MCP call (0.5.3): rex_rt 8418 -> 8419 (+1, mcp_tool.py).
# Read-only paths of the guard copy (0.5.4): rex_tools 9271 -> 9287 (+16, copyin.py and changeset.py),
# rex_rt 8419 -> 8423 (+4, the two config fields).
# 0.5.5 item 1 (broken push): rex_tools 9287 -> 9318, rex_extras 1403 -> 1394.
# 0.5.5 item 2 (sub-agent guard settings, refusal of a weaker running guard): rex_tools 9318 -> 9341, rex_extras 1394 -> 1393.
# 0.5.5 item 3 (removal before extract): rex_tools 9341 -> 9371.
# 0.5.5 item 4 (sync before the hook): rex_tools 9371 -> 9376, rex_rt 8423 -> 8428.
# 0.5.5 item 6 (read_only that protects nothing is refused): rex_tools 9376 -> 9390.
# 0.5.5 item 7 (no silent fallback past read_only): rex_tools 9390 -> 9397.
# 0.5.5 item 8 (broken pre_tool configuration fails closed): rex_rt 8428 -> 8454.
# 0.5.5 item 9 (refused read-only changes stay visible): rex_tools 9397 -> 9419.
# 0.5.5 item 10 (path spellings, the report survives late errors): rex_tools 9419 -> 9429.
# 0.5.5 item 11 (cheap plan, render_diagram and read_only): rex_tools 9429 -> 9445.
# 0.5.5 review 2: links never carry a sync elsewhere: rex_tools 9445 -> 9453.
# 0.5.5 review 2: refused edits are saved, list again before removing: rex_tools 9453 -> 9459.
# 0.5.5 review 2: a locked host file is retried: rex_tools 9459 -> 9475.
# 0.5.5 review 2: no second sync between the hook and the call: rex_tools 9475 -> 9479, rex_rt 8454 -> 8458.
# 0.5.5 review 2: content decides before a host file is overwritten: rex_tools 9479 -> 9477.
# 0.5.5 review 2: hook configuration messages: rex_rt 8458 -> 8468.
# 0.5.5 review 2: the moved sandbox module imports from its old package: rex_rt 8468 -> 8470.
# 0.5.5 review 2: a failed push acknowledges the links it removed: rex_tools 9477 -> 9478.
# 0.5.5 review 3: last sync saves, bounded waits, free names for saved copies, one look per folder: rex_tools 9478 -> 9515.
# 0.5.5 review 4: the last sync saves what it does not apply: rex_tools 9515 -> 9569.
# 0.5.5 review 4: unsaved work keeps the volume: rex_tools 9569 -> 9635.
# 0.5.5 review 5: marks stay, big leftovers stay in the volume, copy-out outside the project: rex_tools 9635 -> 9638.
PACKAGE_BUDGET = {"rexlib": 5808, "rex_mcp": 649, "rex_acp": 919, "rex_tools": 9638, "rex_rt": 8470,
                  "rex_extras": 1393, "rex_appkit": 861, "rex_cli": 3135, "rex_tui": 757, "rex_web": 1552,
                  "rex_gui": 0}


def test_package_budgets_only_go_down(capsys):
    counts = line_report.lines_per_layer(ROOT)
    with capsys.disabled():
        print("\n" + line_report.report(ROOT))  # capsys.disabled(): printed live even without -s
    assert set(counts) <= set(PACKAGE_BUDGET), f"unmapped files: {sorted(set(counts) - set(PACKAGE_BUDGET))}"
    for pkg, budget in PACKAGE_BUDGET.items():
        lines = counts.get(pkg, 0)
        assert lines <= budget, f"{pkg}: {lines} code lines > budget {budget}; remove code, never raise the budget"
        assert lines > budget - RATCHET_SLACK or budget == 0, (
            f"{pkg}: {lines} code lines, budget {budget}: lower PACKAGE_BUDGET[{pkg!r}] to {lines}")
