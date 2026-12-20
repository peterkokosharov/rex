#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R03 - streaming, cancel, SSE (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R03: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R03 this file is frozen (rust/KIT.sha256).
# Checks:
#   R03.1: `test_rexlib_streaming`, `test_rexlib_loop_streaming`, `test_rexlib_gateway_stream` GREEN both backends
#   R03.2: stop after 2 chunks -> mock connection closed < 1 s (`/mock/stats`)
#   R03.3: trickle stream 3x the idle limit with data every 0.2x completes; silence 1.5x the idle limit fails with a timeout error (both backends)
#   R03.4: every case of the frozen `rust/data/sse_rexlib.json` through the kernel backend equals the golden
#   R03.5: an event > 4 MiB and a stream > 64 MiB fail exactly as rexlib's Python path fails, on both backends
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r03.sh"
exit 1
