#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R02 - rexlib HTTP backend (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R02: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R02 this file is frozen (rust/KIT.sha256).
# Checks:
#   R02.1: all `tests/test_rexlib_*` that touch providers/transport GREEN with both backends, same pass list
#   R02.2: canary key `test-key-canary-0001` and the query string never in any error message (both backends)
#   R02.3: plain http to a non-loopback host refused before any byte (both backends)
#   R02.4: the kernel library missing -> stdlib backend, `backend_info()` says why, one DEBUG log line, no WARNING
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r02.sh"
exit 1
