#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R05 - fs search in rex-fs (only if the R01 review said GO) (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R05: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R05 this file is frozen (rust/KIT.sha256).
# Checks:
#   R05.1: fs goldens (from the real `_fallback.grep/glob` on a fixture tree; literal and regex patterns) equal
#   R05.2: speedup >= `[a] fs_speedup_x` red (literal patterns)
#   R05.3: symlink loop fixture terminates; a 1 GB sparse file is skipped by the size cap
#   R05.4: free mid-iteration stops the walk < 1 s
#   R05.5: (kit) `check_rules.py --step R05` prints `RULES: OK` (the Rust rules are active from here)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r05.sh"
exit 1
