#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5, claude-sonnet-5-5
#
# The base gate of the rex CLI kit (section 2 of kit-cli/tools/gate.sh). KIT-OWNED; the implementer never edits it.
# K1b version: the header check (tools/check_ai_header.py) and the whole rex python suite (pytest.ini_options of
# pyproject.toml: testpaths tests, no `live` tests), run through the kit's runner kit-cli/tools/run_pytest.py
# --junitxml kit-cli/run/base-junit.xml --child-flag -P (the pytest child: no cwd on sys.path, so a pytest.py or
# sitecustomize.py in the tree is never imported at start; its plugin sends signed per-test records to the parent,
# which writes the XML after the child exited) with -c pyproject.toml --rootdir . -o "pythonpath=." and no plugin
# autoload. The verdict is the runner's exit code AND the XML: check_junit.py with the sha256 the runner printed
# (a file written after the run started, no failure or error, skips at most [base] pytest_skipped_max, at least one
# pass); gate.sh counts the passes from the same XML (check_rules.py --counts). Quarantine (plan K1c): the tests
# listed for this platform in the kit's kit-cli/quarantine.toml are deselected (a module that skips itself at
# import: ignored), each printed as "QUARANTINED <id>: <reason>"; gate.sh section 5 then demands "N deselected" =
# exactly their number and no plain skip ([base] pytest_skipped_max = 0).
# tests/cli/ (the step tests of C01-C24) is NOT part of the base run (--ignore=tests/cli): those tests are judged by
# their own step gate (check lines, mutation gate, RED-by-assertion in a tests commit) and replayed by gate.sh --all;
# if the base gate ran them, every correct "CNN: tests" commit would make the base RED (K1b decision: plan gap).
# Python: $REX_PY, else the dev venv (.venv-test/bin/python or .venv-test/Scripts/python.exe; TESTING.md section 2).
# Runs in the tree under test (env REX_REPO, set by gate.sh; default: the checkout holding this file).
# Prints "BASE: passed=<n>" (the runner's pass count); last line "BASE: GREEN" or "BASE: RED".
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
  echo "== rex python suite (kit runner)"
  junit=kit-cli/run/base-junit.xml
  rm -f "$junit"; : > kit-cli/run/base-junit.start
  env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
      "$PY" -I "$KIT/kit-cli/tools/run_pytest.py" --junitxml "$junit" --child-flag -P -- -q -rfEs \
      -p no:cacheprovider -c pyproject.toml --rootdir . -o "pythonpath=." --ignore=tests/cli "${QARGS[@]}" < /dev/null \
      > kit-cli/run/base-pytest.out 2>&1
  brc=$?
  cat kit-cli/run/base-pytest.out
  sha="$(sed -n 's/^RUN_PYTEST: .* sha256=\([0-9a-f]\{64\}\)\r\{0,1\}$/\1/p' kit-cli/run/base-pytest.out | tail -n 1)"
  [ "$brc" = 0 ] || red "rex python suite (kit runner exit $brc)"
  if [ -z "$sha" ]; then
    red "rex python suite (no RUN_PYTEST line from the kit runner)"
  else
    skips="$(python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["base"]["pytest_skipped_max"])' \
        "$KIT/kit-cli/budgets.toml" | tr -d '\r')"
    python3 -I "$KIT/kit-cli/tools/check_junit.py" "$junit" --min-passed 1 --newer kit-cli/run/base-junit.start \
        --sha256 "$sha" --allow-skipped "$skips" || red "rex python suite (JUnit XML)"
    # plan K1c/K2: the passed count of this run (the runner's own line), for kit-cli/baseline-counts.json
    echo "BASE: passed=$(sed -n 's/^RUN_PYTEST: tests=[0-9]* passed=\([0-9]*\) .*/\1/p' kit-cli/run/base-pytest.out | tail -n 1)"
  fi
fi

if [ "$rc" = 0 ]; then echo "BASE: GREEN"; else echo "BASE: RED"; fi
exit "$rc"
