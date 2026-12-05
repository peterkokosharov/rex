#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Gate R08 - packaging + portability (rust/STEPS.md). Kit skeleton: it FAILS until the implementer writes the checks in the
# commit "R08: tests - ...". Rules (STEPS.md, rules for every step 2): keep this comment block; source
# rust/lib/check.sh; one 'check <id> -- <command>' per id below that is not marked (kit) (gate.sh runs those
# itself); then check_done. Never print an OK line yourself. Commands only as RULES.md G1 allows
# (python3 -m pytest -q test_rNN_k*.py::NAME, cargo test --test rNN_k*, bash rust/gates/gNN.sh; bound to the id); limits only from rust/budgets.toml; helpers in rust/support/. Runs from the rex root
# with rust/run/kernel.env exported. After the reviewer's ACCEPT of R08 this file is frozen (rust/KIT.sha256).
# Checks:
#   R08.1: two fresh venvs (with / without the `kiko-kernel` wheel), one prompt against the mock: equal output
#   R08.2: `rexlib.backend_info()` names the right backend in both
#   R08.3: the built rexlib wheel tag is `py3-none-any`; `REXLIB_TEST_INSTALLED=1` run of `tests/test_rexlib_installed.py` GREEN in the venv with the kernel
#   R08.4: (kit) `grep -rniE 'twine|pypi-publish|PYPI|repository-url' rust/tools-lib rust/ci/rex-kernel.yml` finds nothing
#   R08.5: (kit) `check_ci.py rust/ci/rex-kernel.yml`: no `continue-on-error`, no `|| true` / `|| :`, no `if:` except `if: always()` / `if: failure()`, no test filters, runs `pytest` (and `cargo test` if rex-fs exists)
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
echo "NOT IMPLEMENTED: rust/gates/r08.sh"
exit 1
