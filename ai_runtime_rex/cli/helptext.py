# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""``rex help`` and ``rex help MODE``: every mode with one paragraph, its options and its honest status.

The status texts are NOT here: they live in ``launch.STATUS`` (built on ``launch.NOT_IMPLEMENTED``) and the row
format of ``launch.mode_lines``; this module only adds the prose. ``tests/test_help_docs.py`` keeps the man page,
README.md and docs/WINDOWS.md equal to both.
"""

from __future__ import annotations

import sys
import textwrap

from . import launch

NONE = "(none)             no options"
# mode -> (command, one-line summary, paragraph, options)
MODES: dict[str, tuple[str, str, str, list[str]]] = {
    "rt": ("rex rt [ARGS]", "the ai-rex engine and its interactive prompt",
           "Without arguments: the interactive prompt (rexlib.cli) with the rex tools; its label is \"ai-rex>\" when an external "
           "kiko is running (the engine talks to that service) and \"rex>\" otherwise. With arguments: the ai-rex "
           "engine, exactly like \"ai-rex ARGS\" (same output, exit code and pipes). Works everywhere, also in "
           "scripts.", ["(none)             the prompt: /help /tools /cost /model /quit",
                        "ARGS               passed to ai-rex; see rex rt --help for every flag"]),
    "cli": ("rex cli", "the terminal UI (chat, menus, panels)",
            "A text user interface built on py-vision-free: a chat with the ai-rex engine (the engine runs as a "
            "child process and stops with the window). Enter sends, Alt+Enter breaks the line, Esc or Ctrl+C stops "
            "the running answer, /exit or Alt-X leaves. A permission question opens a box: Deny (default for Esc), "
            "Allow once, Allow for session. It needs a real terminal (on Windows use Windows Terminal). Menu "
            "entries that are not built show \"" + launch.NOT_IMPLEMENTED + "\".",
            ["-m, --model NAME   model (default: rex.config, AI_REX_MODEL, sonnet)",
             "--base-url URL     backend (default: rex.config, AI_REX_BASE_URL, http://127.0.0.1:4000)",
             "--workspace DIR    folder the agent works in (default: the current folder)",
             "--local-tools      DEV ONLY: run the tools on this machine, not in the Docker guard"]),
    "autodiscovery": ("rex auto (autodiscovery)", "find the tools on this machine and save them (long name: rex autodiscovery)",
                      "Looks at your computer and prints what is there and what is missing: the tools (Java, Python, "
                      "Maven, Gradle, Sonar, IDEs, git, databases, ...), containers and WSL distros, your language and "
                      "terminal, and the AI backend (kiko up or down, /health only). Search order: ~/tools first (your "
                      "portable folder), then the environment homes, PATH, the registry and the usual folders. It saves "
                      "the result to the inventory in rex's state folder (not in any repository) unless --dry-run. "
                      "rex autodiscovery is the same command. It never starts a daemon, VM or WSL distro, never pulls "
                      "anything and never changes the machine. rex sysinfo is the quick version of the same engine; "
                      "the installer runs rex auto once at the end.",
                      ["--quick            lookups only (no version commands), like rex sysinfo",
                       "--all              also the P1 tools (C/C++, Rust, Go, .NET, more databases, ...)",
                       "--json             machine-readable output", "--dry-run          print, do not save",
                       "--section NAME     one part: runtimes, build, debug, sonar, browsers, ides, vcs, containers, "
                       "databases, agents, machine, language, environment, backend, findings, missing"]),
    "wizard": ("rex wizard", launch.PLANNED["wizard"],
               "Will let you allow or deny rex's tools (bash, file write, git, web fetch, MCP, ...) and install or "
               "remove plug-ins through the plug-in host. It reads the inventory to know what "
               "is possible on this machine. Until then edit rex.config by hand (see rex.config.example).", [NONE]),
    "ui": ("rex ui", "the desktop window",
           "A desktop window for rex. Planned; the command only reports its status and exits with 2.", [NONE]),
    "web": ("rex web", "the browser UI",
            "The browser front-end of rex. It is not in this release: it is being built on branch feat/web. The "
            "command only reports its status and exits with 2.", [NONE]),
    "llmproxy": ("rex llmproxy [--port N] [--host H]", "serve rex's models as an OpenAI-compatible endpoint",
                 "Will make rex itself a provider: another rex, goose, opencode or a script connects to "
                 "http://127.0.0.1:PORT/v1 and uses the models rex is configured for (kiko, direct providers, the "
                 "Claude CLI gateway). Planned; the command only reports its status and exits with 2 (design: "
                 "docs/design/2026-12-13-rex-llmproxy.md).",
                 ["--port N           port to listen on", "--host H           address to bind (default 127.0.0.1)",
                  "--no-auth          no token; only with a loopback --host",
                  "--show-token       print the token and exit (the only way to see it)"]),
    "mcp-server": ("rex mcp-server [--port N] [--stdio]", "serve rex's tools to any MCP client",
                   "Will expose the tools rex has (read, search, and with explicit flags write and shell, all inside "
                   "rex's guard) as an MCP server over stdio or on --port, for Claude Code, goose or another rex. "
                   "Planned; the command only reports its status and exits with 2 (design: "
                   "docs/design/2026-12-13-rex-mcp-server.md).",
                   ["--port N           listen on 127.0.0.1:N (HTTP)", "--stdio            talk over standard input/output",
                    "--allow-network    also webfetch and websearch (default: read-only file tools)",
                    "--allow-write      also write and edit (refused on a network address)",
                    "--allow-shell      also bash and git (refused on a network address)",
                    "--no-auth, --show-token   as in rex llmproxy"]),
    "doctor": ("rex doctor", "which modes work on this machine and why",
               "Checks terminal, display, py-vision-free, rex.config and the backend (kiko on 127.0.0.1:4000) and "
               "prints a modes table. Never changes anything.", [NONE]),
    "sysinfo": ("rex sysinfo [--json]", "quick check of this machine, updates the inventory",
                "One engine with rex auto, at quick depth (no version commands): prints OS, host application, container "
                "and channel (each value with its source), then everything the inventory knows, re-checked cheaply: "
                "machine, tools, containers and WSL, your language and terminal (live), the backend. It updates the "
                "inventory and says \"run rex auto\" when there is no full scan or it is old.",
                ["--json             machine-readable output", "--dry-run          print, do not save",
                 "--section NAME     one part (as in rex auto)"]),
    "help": ("rex help [MODE]", "this text, or the help of one mode",
             "Without MODE: all modes with their status. With MODE (rt, cli, auto or autodiscovery, wizard, ui, web, llmproxy, mcp-server, doctor, sysinfo, "
             "help): one paragraph, the options and the status. \"rex MODE --help\" does the same; "
             "\"rex rt --help\" shows the ai-rex flags.", ["MODE               one of the words above"]),
}
assert tuple(MODES) == tuple(launch.STATUS)  # one list of modes, here and in launch.STATUS


def overview(m: launch.Machine, version: str) -> str:
    """``rex help``: every mode with its status, then what works on this machine."""
    lines = [f"rex {version}: one command for every ai-rex mode", launch.USAGE, ""]
    for name, (command, summary, _para, _opts) in MODES.items():
        lines.append(f"  {command:<22} {summary}")
        lines.append(f"  {'':<22} status: {launch.STATUS[name]}")
    lines += ["", "More: rex help MODE, the man page (man rex; Linux and macOS) and docs/WINDOWS.md (Windows).",
              "", "modes here:"]
    lines += [f"  {name:<6} {'yes' if ok else 'no '}  {why}" for name, ok, why in launch.modes(m)]
    return "\n".join(lines)


def mode_help(name: str) -> str:
    """``rex help MODE``: usage, one paragraph, options and the status."""
    command, summary, paragraph, options = MODES[name]
    return "\n".join([f"{command}: {summary}", "", textwrap.fill(paragraph, 78), "", "options:",
                      *[f"  {o}" for o in options], "", f"status: {launch.STATUS[name]}"])


def main(words: list[str], m: launch.Machine, version: str) -> int:
    """``rex help [MODE]``; returns the exit code (2 for an unknown MODE)."""
    if not words:
        print(overview(m, version))
        return 0
    topic = launch.canonical(words[0])
    if topic in MODES or topic in ("-h", "--help"):
        print(mode_help(topic if topic in MODES else "help"))
        return 0
    print(f"rex help: unknown mode '{words[0]}' (modes: {', '.join(MODES)})", file=sys.stderr)
    return launch.EXIT_USAGE
