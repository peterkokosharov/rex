# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-5
# Licensed under MIT License

"""Allow-list tables of test_layering.py (frozen debts; each may only shrink). Imported by that test as a plain module."""

from __future__ import annotations

# (rule, repo-relative file) -> (number of violations allowed, why). Delete entries as the cleanup fixes them.
ALLOWED: dict[tuple[str, str], tuple[int, str]] = {
    ("engine-imports-ui", "ai_runtime_rex/core/__init__.py"): (1, "C1/C16"),
    ("engine-imports-ui", "ai_runtime_rex/core/acp/server.py"): (1, "C1/C16"),
    ("library-atexit.register", "ai_runtime_rex/core/agent/loop.py"): (1, "C4"),
    ("library-atexit.register", "ai_runtime_rex/core/permissions/allow_buffer.py"): (1, "C4"),
    ("library-print", "ai_runtime_rex/core/agent/gate.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/agent/instructions.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/agent/loop.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/config/paths.py"): (3, "C5"),
    ("library-print", "ai_runtime_rex/core/guard/__init__.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/permissions/allow_buffer.py"): (1, "C5"),
    ("library-print", "ai_runtime_rex/core/profiles/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/skills/cli.py"): (6, "C5"),
    ("library-print", "ai_runtime_rex/core/tools/mcp_tool.py"): (2, "C5"),
    ("library-print", "ai_runtime_rex/core/trust.py"): (1, "C5"),
    ("library-signal.signal", "ai_runtime_rex/core/agent/sigint.py"): (1, "C3"),
    ("third-party-import", "ai_runtime_rex/appkit/sysinfo.py"): (3, "vendored `inventory` loaded by name via importlib"),
    ("third-party-import", "ai_runtime_rex/core/cli/readline.py"): (1, "C17 / optional Windows readline"),
    ("third-party-import", "ai_runtime_rex/core/guard/sandbox.py"): (1, "C17 / optional Windows readline"),
    ("upward-import", "ai_runtime_rex/core/acp/server.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/config/paths.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/hooks/__init__.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/profiles/cli.py"): (1, "C11/C13 layering upside down"),
    ("upward-import", "ai_runtime_rex/core/session/__init__.py"): (1, "C11/C13 layering upside down"),
}
ALLOWED_TOTAL = 38  # frozen sum of the counts above: lower it when an entry shrinks, never raise it
# (importing layer, imported layer) -> (imports allowed, why). The list may only shrink: a fixed edge must go.
RANK_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_acp', 'rex_rt', 'ai_runtime_rex/core/acp/server.py'): (2, 'ACP server and the JSONL bridge drive the agent loop and Config directly (steps 7-9 put them behind Session)'),
    ('rex_acp', 'rex_rt', 'ai_runtime_rex/core/cli/jsonl_bridge.py'): (5, 'ACP server and the JSONL bridge drive the agent loop and Config directly (steps 7-9 put them behind Session)'),
    ('rex_cli', 'rex_tui', 'ai_runtime_rex/cli/launch.py'): (4, 'launch.py (the `rex` command) starts the TUI and shows its help text/sysinfo (step 10-11b: launcher stays, TUI behind a function)'),
    ('rex_cli', 'rex_web', 'ai_runtime_rex/cli/launch.py'): (1, 'launch.py starts the web front-end in-process (step 11b: start it as a child)'),
    ('rex_rt', 'rex_cli', 'ai_runtime_rex/core/__init__.py'): (1, 'core/__init__ imports the REPL package (step 12 cuts it)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/guard/sandbox.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/permissions/__init__.py'): (1, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tools', 'rex_rt', 'ai_runtime_rex/core/tools/__init__.py'): (2, 'guard/permissions/tools read core.config, logging and the _shim (step 6: tools take options, not Config)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/actions.py'): (2, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/app.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/chat.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/helptext.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/main.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_tui', 'rex_cli', 'ai_runtime_rex/cli/sysinfo.py'): (1, 'TUI uses launch.py and paths.py of the `rex` launcher (step 10 moves paths to rex_appkit)'),
    ('rex_web', 'rex_cli', 'ai_runtime_rex/web/config.py'): (1, 'web config/rexproc import cli.paths (install paths; step 10 moves them to rex_appkit)'),
    ('rex_web', 'rex_cli', 'ai_runtime_rex/web/rexproc.py'): (1, 'web config/rexproc import cli.paths (install paths; step 10 moves them to rex_appkit)'),
}
RANK_ALLOWED_TOTAL = 26  # frozen sum of the counts above: lower it when an entry shrinks, never raise it
# (layer, third-party root) -> (imports allowed, why): optional or soon-to-go uses. May only shrink.
THIRD_PARTY_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_appkit', 'inventory', 'ai_runtime_rex/appkit/sysinfo.py'): (3, 'vendored `inventory` package, loaded by name with importlib (vendor/ is put on sys.path at run time); stays a third-party name for the scan so any other file using it fails'),
    ('rex_cli', 'pyreadline3', 'ai_runtime_rex/core/cli/readline.py'): (1, 'optional Windows readline, imported in a try block'),
    ('rex_tools', 'redis', 'ai_runtime_rex/core/guard/sandbox.py'): (1, 'guard sandbox talks to Redis in a lazy import, only in the container (step 6)'),
}
THIRD_PARTY_ALLOWED_TOTAL = 5  # frozen sum of the counts above: lower it when an entry shrinks, never raise it
# (front-end layer, engine module) -> (imports allowed, why). May only shrink; rex_tui, rex_web and rex_gui take none.
FRONT_END_ALLOWED: dict[tuple[str, str, str], tuple[int, str]] = {
    ('rex_cli', 'ai_runtime_rex.core', 'ai_runtime_rex/rt/__init__.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/__main__.py'): (2, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/cli_args.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/commands.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/repl_commands.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core', 'runtime/setup.py'): (1, 'Config, cli and package-level names of the engine; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.acp', 'runtime/__main__.py'): (2, 'ACP server start for `--acp`; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'ai_runtime_rex/rt/parts.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/__main__.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/cli_args.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/commands.py'): (1, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/oneshot.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/repl_commands.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.agent', 'runtime/setup.py'): (2, 'line REPL builds and drives the agent loop and gate directly; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'ai_runtime_rex/core/cli/__init__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'ai_runtime_rex/rt/__main__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.cli', 'runtime/__main__.py'): (1, 'REPL pieces (render, parser) of the old core/cli; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'ai_runtime_rex/rt/parts.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'runtime/__main__.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.config', 'runtime/repl_commands.py'): (2, 'settings and paths for the REPL, setup and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'ai_runtime_rex/core/cli/render.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/__main__.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/commands.py'): (2, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.guard', 'runtime/setup.py'): (1, 'sandbox choice in the REPL and one-shot; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.hooks', 'runtime/__main__.py'): (1, 'REPL hook listing; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/oneshot.py'): (1, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/repl_commands.py'): (3, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.llm', 'runtime/repl_helpers.py'): (1, 'REPL model registry and client; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'ai_runtime_rex/rt/__main__.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'ai_runtime_rex/rt/parts.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/__main__.py'): (2, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/cli_args.py'): (1, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/repl_commands.py'): (4, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.permissions', 'runtime/setup.py'): (4, 'REPL permission prompts, rules, allow buffer; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.profiles', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'profile CLI sub-command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.session', 'runtime/commands.py'): (1, 'session store for --continue; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.session', 'runtime/oneshot.py'): (1, 'session store for --continue; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.skills', 'ai_runtime_rex/core/skills/cli.py'): (1, 'skills CLI sub-command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/core/cli/shell.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/rt/parts.py'): (3, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'ai_runtime_rex/runtime/shellsetup.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'runtime/commands.py'): (5, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.tools', 'runtime/repl_commands.py'): (1, 'REPL builds the tool list; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.core.trust', 'ai_runtime_rex/core/profiles/cli.py'): (1, 'folder trust prompt; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.extras.orchestrator', 'runtime/commands.py'): (1, 'REPL orchestrator command; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.envconfig', 'runtime/setup.py'): (1, 'AI_REX_* env parsing; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.providers', 'runtime/repl_commands.py'): (1, 'backend choice; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'ai_runtime_rex/runtime/shellsetup.py'): (2, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'runtime/cli_args.py'): (1, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
    ('rex_cli', 'ai_runtime_rex.runtime.rexconfig', 'runtime/setup.py'): (2, 'rex.config reading; step 10 puts the REPL on rex_rt.Session'),
}
FRONT_END_ALLOWED_TOTAL = 77  # frozen sum of the counts above: lower it when an entry shrinks, never raise it
