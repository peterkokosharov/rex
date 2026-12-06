#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Accept one step (docs/plans/2026-12-06-rex-cli.md section 4.1 row 8). KIT-OWNED; the owner runs it.
# Usage: bash kit-cli/tools/accept.sh CNN
# Interim version (K1a): it refuses a step that may not be accepted on this branch (kitconf.py branch-check: real
# steps only on rex-cli, proof steps only on a proof branch) and a step whose gate is not GREEN. Freezing the step's
# files, the "KIT: CNN accept" commit, the rex-cli-kit-<sha12> tag and the check of the Claude review's last
# "VERDICT: ACCEPT" line come in K2; until then it stops with "NOT ACCEPTED" after a GREEN gate.
# Last line "ACCEPTED CNN <sha12>" or "NOT ACCEPTED CNN: <reason>"; exit 0 / 1.
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$(git rev-parse --show-toplevel)" || exit 2
STEP="${1:-}"
[ "$#" = 1 ] && [[ "$STEP" =~ ^C[0-9][0-9]$ ]] || { echo "usage: accept.sh CNN"; exit 2; }
branch="$(git rev-parse --abbrev-ref HEAD 2> /dev/null || echo '?')"
if ! python3 -I "$KIT/kit-cli/tools/kitconf.py" branch-check "$branch" "$STEP"; then
  echo "NOT ACCEPTED $STEP: refused on branch $branch"; exit 1
fi
out="$(bash "$KIT/kit-cli/tools/gate.sh" "$STEP" 2>&1)"
last="$(printf '%s\n' "$out" | tail -n 1)"
if [ "$last" != "GATE: GREEN" ]; then
  printf '%s\n' "$out" | grep -E '^(RED|GATE):' | tail -n 20
  echo "NOT ACCEPTED $STEP: the gate is not GREEN"; exit 1
fi
echo "NOT ACCEPTED $STEP: freeze, accept commit and tag are built in K2"
exit 1
