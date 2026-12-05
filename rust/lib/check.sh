#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The only way a step gate (rust/gates/rNN.sh) may print "OK: <id>". KIT-OWNED (from the kiko lib kit); the
# implementer never edits it.
# What and why: an implementer once printed "verified" for checks that did not run, and a red-team made checks
# green with commands that test nothing (`pytest --co`, `bash -n`, `git diff --quiet`, `cargo test --no-run`) or
# with a pytest hook that forced exit 0. So a check command is one of a few fixed SHAPES (whitelist, below), the
# command is run by this file with the kit's own options, a pytest run is judged from its JUnit XML (written to a
# file this file chooses) plus its exit code, a cargo run from its "test result:" lines plus its exit code, and a
# check that ran no passing test is RED. check_rules.py (rule G1) applies the same whitelist statically.
# Usage in rNN.sh (exact lines, G1 grammar; see rust/RULES.md G1):
#   set -euo pipefail
#   cd "$(git rev-parse --show-toplevel)"
#   source rust/lib/check.sh
#   check R01.1 -- python3 -m pytest -q tests/kernel/test_r01_bench.py      # "OK: R01.1 <token>" only if it passed
#   check_done                                          # last line: exits 1 if any check failed
# Allowed shapes (nothing else; no other option, no wrapper):
#   python3 -m pytest -q FILE[::NAME] [FILE[::NAME] ...]   FILE = an existing tests/**/test_*.py or
#       rust/support/**/test_*.py (ASCII, no ".."). Run as: $REX_PY -I -m pytest -q -p no:cacheprovider
#       -c pyproject.toml --rootdir . -o "pythonpath=. $REX_KERNEL_PY" --junitxml=rust/run/junit-<id>.xml FILES with
#       PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 and no PYTEST_ADDOPTS/PYTEST_PLUGINS. Needs >= 1 passed test case, no
#       failure, error or skip in the XML, and exit 0.
#   cargo test [ARGS]   ARGS only from: --release --locked --offline -q --quiet --lib --test NAME
#       --manifest-path rust/native/Cargo.toml. Needs >= 1 passed, 0 failed, 0 ignored, 0 filtered out, exit 0.
#   bash KITSCRIPT [ARGS]   KITSCRIPT = a reviewer file listed in rust/KIT.sha256 of the kit copy running this
#       file, with that sha256 now (e.g. bash rust/tools/gate.sh R08 --all). Needs exit 0.
# The binary that runs is resolved (readlink -f) and must be a python / cargo (or rustup) / bash binary.
# Token: gate.sh hands a random nonce on file descriptor 3; this file reads it once and closes fd 3, so no test
# command can see it. Each OK line carries sha256("<nonce>:<id>")[:16]; gate.sh accepts only OK lines with the
# right token. Run by hand (no fd 3) the token is "manual" and gate.sh would not accept it.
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

# _check_test_file WORD: '' if WORD names an allowed pytest target, else the reason.
_check_test_file() {
  local w="$1" f="${1%%::*}"
  [[ "$w" =~ ^[A-Za-z0-9_./-]+\.py(::[A-Za-z0-9_]+)?$ ]] || { echo "'$w' is not FILE.py[::NAME] (ASCII)"; return; }
  case "/$f/" in */../*|*/./*) echo "'$w': no . or .. path parts"; return ;; esac
  [[ "$f" =~ ^(tests|rust/support)/([A-Za-z0-9_.-]+/)*test_[A-Za-z0-9_]+\.py$ ]] \
    || { echo "'$f' is not a tests/**/test_*.py or rust/support/**/test_*.py file"; return; }
  [ -f "$f" ] || echo "'$f' does not exist"
}

# _check_shape CMD...: print the kind (pytest|cargo|kit) and return 0, or print the reason and return 1.
_check_shape() {
  local a why prev=""
  case "$1" in
    python3)
      [ "${2:-}" = "-m" ] && [ "${3:-}" = "pytest" ] && [ "${4:-}" = "-q" ] && [ "$#" -ge 5 ] \
        || { echo "python3: only 'python3 -m pytest -q FILE[::NAME]...' (no other option)"; return 1; }
      shift 4
      for a in "$@"; do why="$(_check_test_file "$a")"; [ -z "$why" ] || { echo "$why"; return 1; }; done
      echo pytest ;;
    cargo)
      [ "${2:-}" = test ] || { echo "cargo: only 'cargo test [allowed args]'"; return 1; }
      shift 2
      for a in "$@"; do
        case "$prev" in
          --test) [[ "$a" =~ ^[a-z0-9_]+$ ]] || { echo "--test NAME: plain name"; return 1; }; prev=""; continue ;;
          --manifest-path) [ "$a" = rust/native/Cargo.toml ] || { echo "--manifest-path only rust/native/Cargo.toml"; return 1; }
                           prev=""; continue ;;
        esac
        case "$a" in
          --release|--locked|--offline|-q|--quiet|--lib) ;;
          --test|--manifest-path) prev="$a" ;;
          *) echo "cargo test argument '$a' is not allowed (no filter, --no-run, --, --list, features)"; return 1 ;;
        esac
      done
      [ -z "$prev" ] || { echo "$prev needs a value"; return 1; }
      echo cargo ;;
    bash)
      [ "$#" -ge 2 ] && [[ "$2" =~ ^rust/[A-Za-z0-9_./-]+\.sh$ ]] && _check_listed "$2" \
        || { echo "bash: only a reviewer script listed in rust/KIT.sha256 (unchanged)"; return 1; }
      shift 2
      for a in "$@"; do [[ "$a" =~ ^[A-Za-z0-9_][A-Za-z0-9_.=-]*$|^--[a-z]+$ ]] || { echo "bash arg '$a'"; return 1; }; done
      echo kit ;;
    *) echo "'$1' is not an allowed check command (python3 -m pytest -q FILES, cargo test, bash KITSCRIPT)"; return 1 ;;
  esac
}

# _check_run KIND ID OUT CMD...: run an allowed command the kit's way; exit 0 only if it passed.
_check_run() {
  local kind="$1" id="$2" out="$3" bin junit rc
  shift 3
  case "$kind" in
    pytest)
      bin="$(_check_py)" || { echo "no dev venv python (.venv-test or REX_PY)" > "$out"; return 1; }
      shift 4
      mkdir -p rust/run
      junit="rust/run/junit-$id.xml"; rm -f "$junit"
      ( env -u PYTEST_ADDOPTS -u PYTEST_PLUGINS PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$bin" -I -m pytest -q \
          -p no:cacheprovider -c pyproject.toml --rootdir . -o "pythonpath=. ${REX_KERNEL_PY:-}" \
          --junitxml="$junit" "$@" ) < /dev/null > "$out" 2>&1
      rc=$?
      python3 -I "$_check_kit/rust/tools/check_junit.py" "$junit" --min-passed 1 >> "$out" 2>&1 || { [ "$rc" != 0 ] || rc=1; } ;;
    cargo)
      bin="$(_check_real cargo)" || { echo "cargo not found" > "$out"; return 1; }
      case "${bin##*/}" in cargo|rustup|cargo.exe|rustup.exe) ;; *) echo "cargo resolves to $bin" > "$out"; return 1 ;; esac
      shift
      ( "$bin" "$@" ) < /dev/null > "$out" 2>&1
      rc=$?
      python3 -I "$_check_kit/rust/tools/check_junit.py" --cargo "$out" >> "$out" 2>&1 || { [ "$rc" != 0 ] || rc=1; } ;;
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
  if ! kind=$(_check_shape "$@"); then echo "FAIL: $id: command not allowed: $kind"; _check_failed=1; return 0; fi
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
