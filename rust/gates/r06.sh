#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R06 - lib-rex end to end (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R06: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R06 this file is frozen (rust/KIT.sha256).
# Checks:
#   R06.1: lib-rex e2e (a)-(g) of `docs/design/2026-12-04-lib-rex.md` GREEN on both backends
#   R06.2: the README five-line example run literally on both; storage rows equal
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r06.sh"
exit 1
