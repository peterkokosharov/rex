#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Gate of the toy proof step C00 (installed as kit-cli/gates/c00.sh in the synthetic repo of selftest_toy.py; the
# test file is installed as tests/cli/test_c00_1_toy.py).
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
source kit-cli/lib/check.sh
check C00.1 -- python3 -m pytest -q tests/cli/test_c00_1_toy.py::test_add
check_done
