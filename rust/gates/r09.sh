#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R09 - docs + hand-over (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R09: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R09 this file is frozen (rust/KIT.sha256).
# Checks:
#   R09.1: (kit) `bash rust/tools/gate.sh R08 --all` GREEN (every earlier gate replayed; gate.sh runs it itself)
#   R09.2: every doc link in the new and changed docs resolves to a file
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r09.sh"
exit 1
