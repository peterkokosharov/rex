#!/bin/sh
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# rex from a git checkout (no install). Works from any directory.
#   rex rt ARGS     the ai-rex engine, exactly like "ai-rex ARGS" (never loads the TUI code)
#   rex cli         the terminal UI;  rex doctor, rex help, rex ui, rex web: ai_runtime_rex.cli.launch
here="$(cd "$(dirname "$0")" && pwd)"
export PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}"
if [ "${1-}" = rt ]; then shift; exec python3 -P -m runtime "$@"; fi
exec python3 -P -m ai_runtime_rex.cli.launch "$@"
