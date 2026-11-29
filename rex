#!/bin/sh
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# rex from a git checkout (no install). Works from any directory.
#   rex | rex cli   the terminal UI
#   rex rt ARGS     the ai-rex engine, exactly like "ai-rex ARGS" (never loads the TUI code)
here="$(cd "$(dirname "$0")" && pwd)"
mod=ai_runtime_rex.cli.main
if [ $# -gt 0 ]; then
    case "$1" in
        rt) mod=runtime; shift ;;
        cli) shift ;;
        *) echo "usage: rex [cli] | rex rt [ai-rex arguments]" >&2; exit 2 ;;
    esac
fi
PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m "$mod" "$@"
