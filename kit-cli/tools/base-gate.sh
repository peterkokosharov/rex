#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: openai/gpt-5-4
#
# Base gate for the rex CLI kit. No kernel, no cargo/Rust rules.
# Runs the rex python suite and writes JUnit XML for count/marker checks.
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
PY="${REX_PY:-}"
if [ -z "$PY" ]; then
  for c in .venv-test/bin/python .venv-test/Scripts/python.exe python3 python; do
    if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
    if [ -x "$c" ]; then PY="$c"; break; fi
  done
fi
[ -n "$PY" ] || { echo "RED: no python found"; exit 1; }
mkdir -p kit-cli/run
# header check
"$PY" -I tools/check_ai_header.py > kit-cli/run/base-header.out 2>&1 || { cat kit-cli/run/base-header.out; echo "RED: header check failed"; exit 1; }
# python suite (junit)
"$PY" -m pytest -q -rfE -p no:cacheprovider --junitxml kit-cli/run/base-junit.xml
echo "BASE: OK"
