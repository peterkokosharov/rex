#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The only way a step gate (kit-cli/gates/rNN.sh) may print "OK: <id>". KIT-OWNED (from the kiko lib kit); the
# implementer never edits it.
# What and why: an implementer once printed "verified" for checks that did not run, and red-teams made checks
# green with commands that test nothing (`pytest --co`, `bash -n`, `cargo test --no-run`, `bash kit-cli/lib/check.sh`),
# with an unrelated test file, with a pytest hook that forced exit 0, with a test that wrote a passing JUnit file
# and left with os._exit(0), and with a kikokernel.py that shadowed the pinned wrapper; red-team 4 found pytest's
# own JUnit path from inside a test (pytestconfig.option, gc, sys._getframe) and forged that file. So a check
# command is one of a few fixed SHAPES bound to its check id (whitelist, below), the command is run by this file
# with the kit's own options, and a pytest run goes through kit-cli/tools/run_pytest.py (kit copy): pytest runs in a
# CHILD process whose plugin sends HMAC-signed per-test records (per-run key handed over a pipe) to the parent; the
# parent alone judges them (missing/unsigned/short records, a child exit code that does not match = RED) and
# writes the JUnit XML file (random name in a fresh temp dir outside the repo) after the child exited; check_junit.py
# then requires EXACTLY the named tests in that file, with the sha256 the parent printed. A cargo run is judged
# from its "test result:" lines plus its exit code.
# check_rules.py (rule G1) applies the same whitelist statically.
# Usage in rNN.sh (exact lines, G1 grammar; see rust/RULES.md G1):
#   set -euo pipefail
#   cd "$(git rev-parse --show-toplevel)"
#   source kit-cli/lib/check.sh
#   check C01.1 -- python3 -m pytest -q tests/kernel/test_r01_1_bench.py::test_bench_twice  # "OK: C01.1 <token>"
#   check_done                                          # last line: exits 1 if any check failed
# Allowed shapes for check id RNN.k (nothing else; no other option, no wrapper):
#   python3 -m pytest -q FILE::NAME [FILE::NAME ...]   FILE = an existing tests/**/test_rNN_k.py,
#       tests/**/test_rNN_k_*.py, rust/support/**/test_rNN_k.py or rust/support/**/test_rNN_k_*.py (the files of
#       THIS check id; ASCII, no ".."), NAME = a top-level test function of FILE (test*), each word once. Run as:
#       $REX_PY -I $KIT/kit-cli/tools/run_pytest.py --junitxml <fresh temp dir>/junit-<id>-<random>.xml -- -q
#       -p no:cacheprovider -c pyproject.toml --rootdir . --import-mode=importlib -o "pythonpath=$REX_KERNEL_PY ."
#       WORDS (the child: $REX_PY -I ... pytest.main) with PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 and no
#       PYTEST_ADDOPTS/PYTEST_PLUGINS/PYTHONPATH (-I: no cwd, no PYTHONPATH, no user site; the pinned kernel wrapper
#       is the first sys.path entry; importlib mode puts no test folder on sys.path). Needs exit 0 from the parent
#       (clean signed record stream, child exit code matching) and its JUnit file (sha256 as printed) holding exactly
#       the named tests (parametrized ids count as their test), all passed, none skipped/xfail (check_junit.py).
#       Then, on a code commit (REX_CHECK_TESTS unset), the mutation gate kit-cli/tools/mutants.py (rule G4): the same
#       line in a temp copy of the repo against null mutants of the product functions named in the test files'
#       KIT_COVERS; a surviving mutant or a named test that catches none = RED "vacuous test" (red-team 5).
#       run_pytest.py also makes any process the tests started that outlives the test process RED.
#   cargo test [ARGS]   ARGS = exactly one --test rNN_k or --test rNN_k_* (rust/native/tests/rNN_k*.rs, the test
#       target of THIS check id) plus only: --release --locked --offline -q --quiet
#       --manifest-path rust/native/Cargo.toml (no --lib, no filter). Needs >= 1 passed, 0 failed, 0 ignored,
#       0 filtered out, exit 0.
#   bash kit-cli/gates/gNN.sh   (no arguments) the reviewer's own script of THIS step, listed in rust/KIT.sha256 of
#       the kit copy running this file with that sha256 now. Kit library scripts (kit-cli/lib/*.sh) and the kit tools
#       (kit-cli/tools/*.sh) are never check commands. Needs exit 0.
# The binary that runs is resolved (readlink -f) and must be a python / cargo (or rustup) / bash binary.
# Token: gate.sh hands a random nonce on file descriptor 3; this file reads it once and closes fd 3, so no test
# command can see it. Each OK line carries sha256("<nonce>:<id>")[:16]; gate.sh accepts only OK lines with the
# right token. Run by hand (no fd 3) the token is "manual" and gate.sh would not accept it.
# REX_CHECK_TESTS=1 (gate.sh --tests-commit only): after a pytest check, check_junit.py --red-by-assertion judges
# the same runner-written file; if the named tests FAILED by AssertionError (type from the signed records) this
# file prints "RED-BY-ASSERT: <id> <sha256(nonce:<id>:assert)[:16]>", which gate.sh needs for every pytest line.
# A failed check prints "FAIL: <id> (...)" and the command's last 20 output lines, and the gate goes on to the
# next check (so one run shows every failure); check_done then exits 1. The command's own output is indented with
# "  | ", so no line it prints can look like an OK line. Commands run with stdin from /dev/null.
_check_failed=0
_check_seen=" "
_check_nonce=""
_check_kit="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
if { true <&3; } 2> /dev/null; then
  IFS= read -r _check_nonce <&3 || true
  exec 3<&-
fi

_check_token() {
  local h
  if [ -z "$_check_nonce" ]; then echo manual; return; fi
  if command -v sha256sum > /dev/null 2>&1; then h=$(printf '%s' "$_check_nonce:$1" | sha256sum)
  else h=$(printf '%s' "$_check_nonce:$1" | shasum -a 256); fi
  echo "${h:0:16}"
}

# _check_real BIN: the resolved path of an executable (symlinks followed), or nothing.
_check_real() {
  local p
  p="$(command -v "$1" 2> /dev/null)" || return 1
  readlink -f "$p" 2> /dev/null || printf '%s\n' "$p"
}

# _check_py: the python that runs pytest (the dev venv, as the base gate), resolved; empty if none.
_check_py() {
  local p="${REX_PY:-}"
  if [ -z "$p" ]; then
    for p in .venv-test/bin/python .venv-test/Scripts/python.exe ""; do [ -z "$p" ] || [ -x "$p" ] && break; done
  fi
  [ -n "$p" ] && [ -x "$p" ] || return 1
  p="$(readlink -f "$p" 2> /dev/null || printf '%s' "$p")"
  case "${p##*/}" in python|python3|python3.[0-9]*|python.exe|python3.exe) printf '%s\n' "$p" ;; *) return 1 ;; esac
}

# _check_listed FILE: exit 0 if FILE is listed in the running kit's rust/KIT.sha256 with its current sha256.
_check_listed() {
  local f="$1" want have
  want="$(awk -v n="$f" '$2 == n {print $1}' "$_check_kit/rust/KIT.sha256" 2> /dev/null)"
  [ -n "$want" ] && [ -f "$f" ] || return 1
  have="$(tr -d '\r' < "$f" | sha256sum | cut -c1-64)"
  [ "$have" = "$want" ]
}

# _check_test_word ID WORD: '' if WORD is FILE::NAME of a test file of check id ID, else the reason.
_check_test_word() {
  local id="$1" w="$2" nn k f
  nn="${id:1:2}"; k="${id#*.}"
  [[ "$w" =~ ^[A-Za-z0-9_./-]+\.py::test[A-Za-z0-9_]*$ ]] || { echo "'$w' is not FILE.py::NAME (ASCII; NAME = a test function)"; return; }
  f="${w%%::*}"
  case "/$f/" in */../*|*/./*) echo "'$w': no . or .. path parts"; return ;; esac
  [[ "$f" =~ ^(tests|rust/support)/([A-Za-z0-9_.-]+/)*test_r${nn}_${k}(_[A-Za-z0-9_]+)?\.py$ ]] \
    || { echo "'$f' is not a test file of $id (tests/**/test_r${nn}_${k}[_*].py or rust/support/**/test_r${nn}_${k}[_*].py)"; return; }
  [ -f "$f" ] || echo "'$f' does not exist"
}

# _check_shape ID CMD...: print the kind (pytest|cargo|kit) and return 0, or print the reason and return 1.
_check_shape() {
  local id="$1" a why prev="" nn k seen=" " ntest=0
  shift
  nn="${id:1:2}"; k="${id#*.}"
  case "$1" in
    python3)
      [ "${2:-}" = "-m" ] && [ "${3:-}" = "pytest" ] && [ "${4:-}" = "-q" ] && [ "$#" -ge 5 ] \
        || { echo "python3: only 'python3 -m pytest -q FILE::NAME...' (no other option)"; return 1; }
      shift 4
      for a in "$@"; do
        why="$(_check_test_word "$id" "$a")"; [ -z "$why" ] || { echo "$why"; return 1; }
        case "$seen" in *" $a "*) echo "'$a' named twice"; return 1 ;; esac
        seen="$seen$a "
      done
      echo pytest ;;
    cargo)
      [ "${2:-}" = test ] || { echo "cargo: only 'cargo test --test r${nn}_${k}[_*] [allowed args]'"; return 1; }
      shift 2
      for a in "$@"; do
        case "$prev" in
          --test) [[ "$a" =~ ^r${nn}_${k}(_[a-z0-9_]+)?$ ]] \
                    || { echo "--test $a: only the test target r${nn}_${k} or r${nn}_${k}_* of $id"; return 1; }
                  ntest=$((ntest + 1)); prev=""; continue ;;
          --manifest-path) [ "$a" = rust/native/Cargo.toml ] || { echo "--manifest-path only rust/native/Cargo.toml"; return 1; }
                           prev=""; continue ;;
        esac
        case "$a" in
          --release|--locked|--offline|-q|--quiet) ;;
          --test|--manifest-path) prev="$a" ;;
          *) echo "cargo test argument '$a' is not allowed (no --lib, filter, --no-run, --, --list, features)"; return 1 ;;
        esac
      done
      [ -z "$prev" ] || { echo "$prev needs a value"; return 1; }
      [ "$ntest" = 1 ] || { echo "cargo test needs exactly one --test r${nn}_${k}[_*] (the test target of $id)"; return 1; }
      echo cargo ;;
    bash)
      [ "$#" = 2 ] && [ "$2" = "kit-cli/gates/g${nn}.sh" ] && _check_listed "$2" \
        || { echo "bash: only 'bash kit-cli/gates/g${nn}.sh' (the reviewer's script of this step, listed in rust/KIT.sha256, unchanged, no arguments)"; return 1; }
      echo kit ;;
    *) echo "'$1' is not an allowed check command (python3 -m pytest -q FILE::NAME..., cargo test --test, bash kit-cli/gates/gNN.sh)"; return 1 ;;
  esac
}

# _check_run KIND ID OUT CMD...: run an allowed command the kit's way; exit 0 only if it passed. With
# REX_CHECK_TESTS=1 a pytest run that failed by assertion also prints the token-signed RED-BY-ASSERT line.
_check_run() {
  local kind="$1" id="$2" out="$3" bin junit rc tmpd w sha
  local -a expect=()
  shift 3
  case "$kind" in
    pytest)
      bin="$(_check_py)" || { echo "no dev venv python (.venv-test or REX_PY)" > "$out"; return 1; }
      shift 4
      for w in "$@"; do expect+=(--expect "$w"); done
      tmpd="$(mktemp -d "${TMPDIR:-/tmp}/rexcheck.XXXXXXXX")" || { echo "mktemp failed" > "$out"; return 1; }
      junit="$tmpd/junit-$id-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n').xml"; rm -f "$junit"
      : > "$tmpd/start"
      ( env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS -u PYTHONPATH -u REX_CHECK_TESTS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
          "$bin" -I "$_check_kit/kit-cli/tools/run_pytest.py" --junitxml "$junit" -- -q \
          -p no:cacheprovider -c pyproject.toml --rootdir . --import-mode=importlib \
          -o "pythonpath=${REX_KERNEL_PY:+$REX_KERNEL_PY }." "$@" ) < /dev/null > "$out" 2>&1
      rc=$?
      # the parent's own last line (child lines are relayed with "> " in front, so none can look like it)
      sha="$(sed -n 's/^RUN_PYTEST: .* sha256=\([0-9a-f]\{64\}\)$/\1/p' "$out" | tail -n 1)"
      if [ -z "$sha" ]; then
        echo "RED: no RUN_PYTEST line from the kit runner" >> "$out"; [ "$rc" != 0 ] || rc=1
      elif ! python3 -I "$_check_kit/kit-cli/tools/check_junit.py" "$junit" --min-passed 1 --newer "$tmpd/start" \
          --sha256 "$sha" "${expect[@]}" >> "$out" 2>&1; then
        [ "$rc" != 0 ] || rc=1
      fi
      if [ "$rc" = 0 ] && [ "${REX_CHECK_TESTS:-}" != 1 ]; then
        # code commit: the mutation gate (kit-cli/tools/mutants.py): the same tests must FAIL on null mutants of the
        # product functions their KIT_COVERS names, else RED "vacuous test"
        ( env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS -u PYTHONPATH -u REX_CHECK_TESTS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
            "$bin" -I "$_check_kit/kit-cli/tools/mutants.py" -- -q -p no:cacheprovider -c pyproject.toml --rootdir . \
            --import-mode=importlib -o "pythonpath=${REX_KERNEL_PY:+$REX_KERNEL_PY }." "$@" ) < /dev/null >> "$out" 2>&1 \
          || rc=1
      fi
      if [ -n "$sha" ] && [ "${REX_CHECK_TESTS:-}" = 1 ] && [ "$rc" != 0 ] && python3 -I \
          "$_check_kit/kit-cli/tools/check_junit.py" "$junit" --newer "$tmpd/start" --sha256 "$sha" "${expect[@]}" \
          --red-by-assertion >> "$out" 2>&1; then
        printf 'RED-BY-ASSERT: %s %s\n' "$id" "$(_check_token "$id:assert")"   # to the gate, not into $out
      fi
      rm -rf "$tmpd" ;;
    cargo)
      bin="$(_check_real cargo)" || { echo "cargo not found" > "$out"; return 1; }
      case "${bin##*/}" in cargo|rustup|cargo.exe|rustup.exe) ;; *) echo "cargo resolves to $bin" > "$out"; return 1 ;; esac
      shift
      ( "$bin" "$@" ) < /dev/null > "$out" 2>&1
      rc=$?
      python3 -I "$_check_kit/kit-cli/tools/check_junit.py" --cargo "$out" >> "$out" 2>&1 || { [ "$rc" != 0 ] || rc=1; } ;;
    kit)
      bin="$(_check_real bash)" || return 1
      case "${bin##*/}" in bash|bash.exe) ;; *) echo "bash resolves to $bin" > "$out"; return 1 ;; esac
      shift
      ( "$bin" "$@" ) < /dev/null > "$out" 2>&1
      rc=$? ;;
  esac
  return "$rc"
}

check() {
  local id="$1" rc out kind
  [[ "$id" =~ ^R[0-9][0-9]\.[0-9]+$ ]] || { echo "FAIL: check: bad id '$id'"; _check_failed=1; return 0; }
  [ "${2:-}" = "--" ] || { echo "FAIL: $id: usage: check <ID> -- <command...>"; _check_failed=1; return 0; }
  case "$_check_seen" in *" $id "*) echo "FAIL: $id: checked twice"; _check_failed=1; return 0 ;; esac
  _check_seen="$_check_seen$id "
  shift 2
  [ "$#" -gt 0 ] || { echo "FAIL: $id: no command"; _check_failed=1; return 0; }
  if ! kind=$(_check_shape "$id" "$@"); then echo "FAIL: $id: command not allowed: $kind"; _check_failed=1; return 0; fi
  out="$(mktemp)"
  set +e
  _check_run "$kind" "$id" "$out" "$@"
  rc=$?
  set -e
  if [ "$rc" -eq 0 ]; then
    sed 's/^/  | /' "$out"
    printf 'OK: %s %s\n' "$id" "$(_check_token "$id")"
  else
    tail -n 20 "$out" | sed 's/^/  | /'
    printf 'FAIL: %s (exit %s)\n' "$id" "$rc"
    _check_failed=1
  fi
  rm -f "$out"
  return 0
}

check_done() {
  if [ "$_check_failed" != 0 ]; then echo "CHECKS: FAILED"; exit 1; fi
  echo "CHECKS: DONE $(_check_token DONE)"
}
