#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The base gate of the rex CLI kit (section 2 of kit-cli/tools/gate.sh). KIT-OWNED; the implementer never edits it.
# Interim version (K1a): the header check (tools/check_ai_header.py) and the whole rex python suite with JUnit XML
# in kit-cli/run/base-junit.xml (gate.sh counts the passes from it, check_rules.py --counts). K1b replaces the plain
# pytest run with the kit runner (run_pytest.py, judged by check_junit.py). Quarantine (plan K1c): the tests listed
# for this platform in the kit's kit-cli/quarantine.toml are deselected (a module that skips itself at import:
# ignored), each printed as "QUARANTINED <id>: <reason>"; gate.sh section 5 then demands "N deselected" = exactly
# their number and no plain skip ([base] pytest_skipped_max = 0).
# Python: $REX_PY, else the dev venv (.venv-test/bin/python or .venv-test/Scripts/python.exe; TESTING.md section 2).
# Runs in the tree under test (env REX_REPO, set by gate.sh; default: the checkout holding this file).
# Last line "BASE: GREEN" or "BASE: RED".
set -uo pipefail
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ROOT="$(cd "${REX_REPO:-$KIT}" && pwd)"
cd "$ROOT" || exit 2
rc=0
red() { echo "RED: $*"; rc=1; }

PY="${REX_PY:-}"
if [ -z "$PY" ] || [ ! -x "$PY" ]; then
  PY=""
  for c in .venv-test/bin/python .venv-test/Scripts/python.exe; do [ -x "$c" ] && { PY="$c"; break; }; done
fi
mkdir -p kit-cli/run
if [ -z "$PY" ]; then
  red "dev venv python missing (.venv-test, TESTING.md section 2; or set REX_PY)"
else
  echo "== header check"
  "$PY" -I tools/check_ai_header.py || red "header check (tools/check_ai_header.py)"
  echo "== quarantine (kit-cli/quarantine.toml)"
  QARGS=()
  if qout="$(python3 -I "$KIT/kit-cli/tools/quarantine.py" args)"; then
    [ -z "$qout" ] || mapfile -t QARGS < <(printf '%s\n' "$qout" | tr -d '\r')
    python3 -I "$KIT/kit-cli/tools/quarantine.py" list | tr -d '\r'
  else
    printf '%s\n' "$qout"; red "quarantine list (kit-cli/quarantine.toml) malformed"
  fi
  echo "== rex python suite"
  rm -f kit-cli/run/base-junit.xml
  env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS "$PY" -m pytest -q -rfEs -p no:cacheprovider "${QARGS[@]}" \
      --junitxml kit-cli/run/base-junit.xml < /dev/null || red "rex python suite (pytest)"
fi

if [ "$rc" = 0 ]; then echo "BASE: GREEN"; else echo "BASE: RED"; fi
exit "$rc"
