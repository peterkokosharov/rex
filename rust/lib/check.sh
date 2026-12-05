#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The only way a step gate (rust/gates/rNN.sh) may print "OK: <id>". KIT-OWNED (from the kiko lib kit); the
# implementer never edits it.
# What and why: an implementer once printed "verified" for checks that did not run. Here the OK line is printed by
# this function and only when the command really exited 0; check_rules.py (rule G1) allows nothing in a gNN.sh but
# the fixed lines and `check` lines, so a gate cannot echo or printf an OK line by hand.
# Usage in rNN.sh (exact lines, G1 grammar; see rust/RULES.md G1 and kiko lib-kit/RULES-N.md G1):
#   set -euo pipefail
#   cd "$(git rev-parse --show-toplevel)"
#   source rust/lib/check.sh
#   check R01.1 -- python3 -X dev -W error rust/support/bench_twice.py   # "OK: R01.1 <token>" only if exit 0
#   check_done                                          # last line: exits 1 if any check failed
# Token: gate.sh hands a random nonce on file descriptor 3; this file reads it once and closes fd 3, so no test
# command can see it. Each OK line carries sha256("<nonce>:<id>")[:16]; gate.sh accepts only OK lines with the
# right token, so a test that appends "OK: R01.2" to the gate output proves nothing. Run by hand (no fd 3) the
# token is "manual" and gate.sh would not accept it.
# A command is refused (FAIL) when it is trivially true: true, :, test/[ ... ], exit, echo, printf, an
# interpreter with -c/-e inline code or without a script file, etc. Commands run with stdin from /dev/null.
# A failed check prints "FAIL: <id> (exit N)" and the command's last 20 output lines, and the gate goes on to the
# next check (so one run shows every failure); check_done then exits 1. The command's own output is indented with
# "  | ", so no line it prints can look like an OK line.
_check_failed=0
_check_seen=" "
_check_nonce=""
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

# _check_trivial CMD...: exit 0 (and a reason on stdout) if the command proves nothing.
_check_trivial() {
  local w="${1##*/}" a has_file=0 inline=0 mod=0
  case "$w" in
    true|false|:|test|'['|'[['|exit|return|echo|printf|yes|sleep|env|command|builtin|exec|eval|source|.|\
    cat|ls|pwd|which|type|nohup|timeout|xargs|sh|dash|zsh|ksh)
      echo "'$w' proves nothing (run a test script or test runner)"; return 0 ;;
  esac
  case "$w" in
    python|python3|python3.*|bash|perl|ruby|node)
      shift
      for a in "$@"; do
        if [ "$mod" = 1 ]; then
          case "$a" in pytest|unittest) has_file=1 ;; *) echo "'-m $a': only -m pytest / -m unittest"; return 0 ;; esac
          mod=2; continue
        fi
        case "$a" in
          -c|-e|-E|--command|-c*) inline=1 ;;
          -m) mod=1 ;;
          -*) ;;
          *) [ -f "$a" ] && has_file=1 ;;
        esac
      done
      [ "$inline" = 0 ] || { echo "'$w' with inline code (-c/-e) proves nothing"; return 0; }
      [ "$has_file" = 1 ] || { echo "'$w' without an existing script file or -m module"; return 0; }
      ;;
  esac
  return 1
}

check() {
  local id="$1" rc out why
  [[ "$id" =~ ^R[0-9][0-9]\.[0-9]+$ ]] || { echo "FAIL: check: bad id '$id'"; _check_failed=1; return 0; }
  [ "${2:-}" = "--" ] || { echo "FAIL: $id: usage: check <ID> -- <command...>"; _check_failed=1; return 0; }
  case "$_check_seen" in *" $id "*) echo "FAIL: $id: checked twice"; _check_failed=1; return 0 ;; esac
  _check_seen="$_check_seen$id "
  shift 2
  [ "$#" -gt 0 ] || { echo "FAIL: $id: no command"; _check_failed=1; return 0; }
  if why=$(_check_trivial "$@"); then echo "FAIL: $id: trivial command: $why"; _check_failed=1; return 0; fi
  out="$(mktemp)"
  set +e
  ( set -euo pipefail; "$@" ) < /dev/null > "$out" 2>&1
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
