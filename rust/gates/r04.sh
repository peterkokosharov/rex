#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R04 - no hidden retries (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R04: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R04 this file is frozen (rust/KIT.sha256).
# Checks:
#   R04.1: router tests GREEN both backends
#   R04.2: mock request counts after 500 / timeout / drop / 429 scenarios equal the router's planned attempts
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r04.sh"
exit 1
