#!/bin/sh
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# rex (the terminal UI) from a git checkout (no install). Works from any directory.
here="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$here${PYTHONPATH:+:$PYTHONPATH}" exec python3 -P -m ai_runtime_rex.cli.main "$@"
