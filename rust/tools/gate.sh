#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The gate for one rexlib step (rust/STEPS.md). KIT-OWNED; the implementer never edits it. Adapted from the kiko
# lib kit's lib-kit/tools/gate.sh.
# Usage (from anywhere, on branch rust-lib only):  bash rust/tools/gate.sh R01          one step
#                                                 bash rust/tools/gate.sh R08 --all    plus every earlier gate
# Runs: 0 branch is rust-lib; then, BEFORE any executor code runs, it freezes its inputs in memory: the check ids
# and "(kit)" ids of the step(s) from rust/STEPS.md, the [skips] allow-lists and [base] pytest_skipped_max from
# rust/budgets.toml, the text of each rust/gates/rNN.sh, and a sha256 digest of every kit file (and of the rNN.sh
# files it will run). 1 kit unchanged + commit rules (check_kit.py), 2 the rex base gate (rust/tools/base-gate.sh:
# pinned kiko kernel, pre-existing rexlib tests, the rex-fs crate if it exists) and its pass counts against
# rust/baseline-counts.json, 3 rules (check_rules.py), 4 the step gate: the "(kit)" ids are run here; the frozen
# rNN.sh text runs from memory (bash -c) with a random nonce on fd 3 (rust/lib/check.sh); every other id needs
# exactly one `check` line and one OK line carrying the right token, and the number of token-signed OK lines must
# equal the number of check lines, 5 no skip/xfail/ignored/zero-test marker in any test output (N18; the base run of
# the pre-existing tests may have at most [base] pytest_skipped_max plain skips), 6 SKIPPED lines only from the
# step's frozen allow-list (N15). After every run of executor code (base gate, each rNN.sh) and at the end the kit
# digest is compared with the one taken at the start: a kit file changed during the run = RED. A SKIP is never a
# pass. The evidence the reviewer trusts is the CI run of .github/workflows/rex-kernel-gates.yml, not rust/run/
# logs. Full log: rust/run/gate-RNN.log. Last line: "GATE: GREEN" or "GATE: RED".
# The script is functions plus one last line, all parsed before main runs, so editing this file during a run
# changes nothing in that run. PATH is frozen first thing (freeze_path): system dirs first, the Rust toolchain last,
# so a python3/git/sha256sum dropped into a writable dir that came early in PATH is never run. rust/run/kernel.env is
# never sourced: kernel.sh runs before any executor code, its three values are parsed with a strict pattern
# (load_kernel_env) and kept in memory; the file is not read again after executor code ran.

red() { echo "RED: $*" | tee -a "$LOG"; rc=1; }
section() { echo "== $*" | tee -a "$LOG"; }

# kit_digest: one sha256 over every file below KIT_PATHS (frozen list); coreutils only, no repo code.
kit_digest() {
  local p
  for p in "${KIT_PATHS[@]}"; do
    [ -e "$p" ] || continue
    find "$p" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0
  done | sort -zu | xargs -0 -r sha256sum | sha256sum | cut -c1-64
}

# same_digest WHEN: RED (and false) if a kit file or a frozen gate script changed since the start.
same_digest() {
  [ "$(kit_digest)" = "$DIGEST0" ] && return 0
  red "a kit file or gate script was changed while the gate ran ($1): the run proves nothing"
  return 1
}

finish() {
  same_digest "at the end" || true
  if [ "$rc" = 0 ]; then echo "GATE: GREEN" | tee -a "$LOG"; else echo "GATE: RED" | tee -a "$LOG"; fi
}

token() { printf '%s' "$NONCE:$1" | sha256sum | cut -c1-16; }

# freeze_path: system dirs (root-owned) first, the rustup toolchain dir last; nothing from the caller's PATH.
freeze_path() {
  PATH="/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:$HOME/.cargo/bin"
  export PATH
  hash -r
}

# load_kernel_env FILE: set and export KIKO_KERNEL_LIB, REX_KERNEL_PY, REX_KERNEL_COMMIT from FILE without running
# it: only `KEY=value` lines with one of those keys and a value of [A-Za-z0-9_./+:@-]; any other line = RED and
# nothing is set. Never `source` that file: code that ran earlier could have written shell into it.
load_kernel_env() {
  local f="$1" line k v n=0
  local -A val=()
  KIKO_KERNEL_LIB=""; REX_KERNEL_PY=""; REX_KERNEL_COMMIT=""
  [ -f "$f" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    if [[ "$line" =~ ^(KIKO_KERNEL_LIB|REX_KERNEL_PY|REX_KERNEL_COMMIT)=([A-Za-z0-9_./+:@-]+)$ ]]; then
      val[${BASH_REMATCH[1]}]="${BASH_REMATCH[2]}"; n=$((n + 1))
    else
      red "$f: line not of the form KEY=value (3 known keys, plain path characters): ${line:0:80}"; return 1
    fi
  done < "$f"
  [ "$n" = 3 ] && [ "${#val[@]}" = 3 ] || { red "$f: needs exactly the 3 keys once each"; return 1; }
  [[ "${val[REX_KERNEL_COMMIT]}" =~ ^[0-9a-f]{40}$ ]] || { red "$f: REX_KERNEL_COMMIT is not a full sha"; return 1; }
  KIKO_KERNEL_LIB="${val[KIKO_KERNEL_LIB]}"; REX_KERNEL_PY="${val[REX_KERNEL_PY]}"
  REX_KERNEL_COMMIT="${val[REX_KERNEL_COMMIT]}"
  export KIKO_KERNEL_LIB REX_KERNEL_PY REX_KERNEL_COMMIT
}

# kit_check ID: the checks gate.sh runs itself (STEPS.md "(kit)"); exit 0 only when they pass.
kit_check() {
  local id="$1" ok=1
  case "$id" in
    R05.5) python3 -I rust/tools/check_rules.py --step R05 > /dev/null || ok=0 ;;
    R08.4)
      local paths=() p
      # only what this plan writes: rust/tools-lib/ and the implementer's proposed rust/ci/rex-kernel.yml (all of
      # .github/ is kit; the reviewer installs that file there at the R08 ACCEPT)
      for p in rust/tools-lib rust/ci/rex-kernel.yml; do
        [ -e "$p" ] && paths+=("$p")
      done
      if [ "${#paths[@]}" -gt 0 ] && grep -rniE 'twine|pypi-publish|PYPI|repository-url' "${paths[@]}"; then ok=0; fi ;;
    R08.5) python3 -I rust/tools/check_ci.py rust/ci/rex-kernel.yml || ok=0 ;;
    *) echo "gate.sh has no kit check for $id"; ok=0 ;;
  esac
  [ "$ok" = 1 ]
}

# step_gate RNN: kit checks + the frozen rNN.sh text; every id of STEPS.md needs its (token-signed) OK line.
step_gate() {
  local s="$1" g out id kits want text declared ndecl nok=0 kitok=" "
  g="rust/gates/r${s#R}.sh"; out="rust/run/r${s#R}.out"; : > "$out"
  text="${GTEXT[$s]}"; want="${WANT[$s]}"; kits=" ${KITS[$s]} "
  [ -n "$text" ] || { red "$g missing"; return 0; }
  [ -n "${want// /}" ] || red "no check ids for $s in rust/STEPS.md"
  for id in ${KITS[$s]}; do
    if kit_check "$id" >> "$out" 2>&1; then kitok="$kitok$id "; echo "KIT-OK: $id" >> "$out"; fi
  done
  bash -c "$text" "$g" 3<<< "$NONCE" >> "$out" 2>&1 || red "$g failed (see $out)"
  cat "$out" >> "$LOG"
  same_digest "after $g" || return 1
  grep -q 'NOT IMPLEMENTED' "$out" && red "$g is not implemented yet"
  declared=$(printf '%s\n' "$text" | sed -n 's/^check \(R[0-9][0-9]\.[0-9][0-9]*\) -- .*/\1/p')
  ndecl=$(printf '%s' "$declared" | grep -c . || true)
  for id in $want; do
    case "$kits" in
      *" $id "*) case "$kitok" in *" $id "*) ;; *) red "$s: kit check $id failed" ;; esac; continue ;;
    esac
    grep -qx "$id" <<< "$declared" || { red "$g has no line 'check $id -- <command>'"; continue; }
    if grep -qx "OK: $id $(token "$id")" "$out"; then nok=$((nok + 1)); else red "$s: no 'OK: $id' from check.sh"; fi
  done
  for id in $declared; do
    case " $want " in *" $id "*) case "$kits" in *" $id "*) red "$g checks kit id $id itself" ;; esac ;;
                      *) red "$g checks $id, which is not a check id of $s in rust/STEPS.md" ;; esac
  done
  [ "$nok" = "$ndecl" ] || red "$g: $ndecl check lines but $nok token-signed OK lines (a check did not run or failed)"
  grep -qx "CHECKS: DONE $(token DONE)" "$out" || red "$g: check_done did not run to its end"
  python3 -I rust/tools/check_rules.py --out-markers "$out" | tee -a "$LOG" | grep -q . && red "skip markers in $out"
  check_skips "$s" "$out"
  return 0
}

# check_skips RNN FILE: every "SKIPPED: x" in FILE must be in the frozen [skips] allow-list of RNN.
check_skips() {
  local s="$1" f="$2" line
  while IFS= read -r line; do
    grep -qxF "${line#*SKIPPED: }" <<< "${SKIPS[$s]:-}" || red "not allowed for $s: $line"
  done < <(grep -oE 'SKIPPED: .*' "$f" || true)
}

main() {
  freeze_path
  set -uo pipefail
  local step="${1:-}" all="${2:-}" n steps s i branch name base_skips
  [[ "$step" =~ ^R[0-9][0-9]$ ]] || { echo "usage: gate.sh RNN [--all]"; return 2; }
  n=$((10#${step#R}))
  ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  cd "$ROOT" || return 2
  mkdir -p rust/run
  LOG="rust/run/gate-$step.log"; : > "$LOG"
  rc=0

  section "0 branch"
  branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
  if [ "$branch" != "rust-lib" ]; then
    red "gate runs only on branch rust-lib (current: $branch)"
    echo "GATE: RED" | tee -a "$LOG"; return 1
  fi

  # ---- frozen inputs (read before any executor code runs) ----
  steps="$step"
  if [ "$all" = "--all" ]; then for i in $(seq 1 $((n - 1))); do steps="$steps $(printf 'R%02d' "$i")"; done; fi
  declare -gA WANT KITS SKIPS GTEXT
  for s in $steps; do
    WANT[$s]=$(sed -n "/^## $s /,/^## R[0-9]/p" rust/STEPS.md | grep -oE "\[$s\.[0-9]+\]" | tr -d '[]' | sort -u \
               | tr '\n' ' ')
    KITS[$s]=$(sed -n "/^## $s /,/^## R[0-9]/p" rust/STEPS.md | grep -oE "^- \[$s\.[0-9]+\] \(kit\)" \
               | grep -oE "$s\.[0-9]+" | tr '\n' ' ')
    SKIPS[$s]=$(python3 -I -c "import tomllib,sys;print('\n'.join(tomllib.load(open('rust/budgets.toml','rb'))['skips'].get(sys.argv[1],[])))" "$s")
    GTEXT[$s]=""
    if [ -f "rust/gates/r${s#R}.sh" ]; then GTEXT[$s]="$(cat "rust/gates/r${s#R}.sh"; echo x)"; GTEXT[$s]="${GTEXT[$s]%x}"; fi
  done
  base_skips=$(python3 -I -c "import tomllib;print(tomllib.load(open('rust/budgets.toml','rb'))['base']['pytest_skipped_max'])")
  KIT_PATHS=(rust/tools rust/lib rust/reviews rust/include .github rust/README.md rust/PLAN.md rust/STEPS.md
             rust/RULES.md rust/HANDOFF.md rust/budgets.toml rust/KERNEL.pin rust/.gitignore rust/native/clippy.toml
             rust/native/Cargo.toml rust/baseline-counts.json tests/test_rexlib_rules.py rust/native/build.rs
             rust/native/.cargo rust/.cargo .cargo rust/native/.clippy.toml rust/native/rustfmt.toml
             rust/native/.rustfmt.toml rust/native/rust-toolchain rust/native/rust-toolchain.toml rust-toolchain
             rust-toolchain.toml)
  while read -r _ name; do KIT_PATHS+=("$name"); done < <(grep -vE '^(#|$)' rust/KIT.sha256)
  for s in $steps; do KIT_PATHS+=("rust/gates/r${s#R}.sh"); done
  DIGEST0="$(kit_digest)"
  NONCE="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')"
  # the pinned kernel, before any executor code: kernel.sh is kit and builds the pinned kiko commit; its failure is
  # reported by the base gate (section 2), here only the values are taken into memory
  rm -f rust/run/kernel.env
  bash rust/tools/kernel.sh > rust/run/kernel.out 2>&1 || true
  [ -f rust/run/kernel.env ] && load_kernel_env rust/run/kernel.env

  section "1 kit files unchanged, commit rules"
  python3 -I rust/tools/check_kit.py > rust/run/kit.out 2>&1 || red "kit changed or commit rules broken (rust/run/kit.out)"
  cat rust/run/kit.out >> "$LOG"; grep -E '^RED' rust/run/kit.out | head -n 20; tail -n 1 rust/run/kit.out

  section "2 rex base gate (rust/tools/base-gate.sh)"
  bash rust/tools/base-gate.sh > rust/run/base.out 2>&1 || red "base gate: see rust/run/base.out (grep RED:)"
  cat rust/run/base.out >> "$LOG"; grep -E '^RED:' rust/run/base.out | head -n 20 || true
  same_digest "after the base gate" || { finish; return 1; }
  python3 -I rust/tools/check_rules.py --counts rust/run/base.out | tee -a "$LOG" | grep -q . \
    && red "base gate pass counts below rust/baseline-counts.json"

  section "3 rules"
  python3 -I rust/tools/check_rules.py --step "$step" > rust/run/rules.out 2>&1 || red "rules (grep '^RED' rust/run/rules.out)"
  cat rust/run/rules.out >> "$LOG"; grep -E '^RED' rust/run/rules.out | head -n 20

  section "4 step gate rust/gates/r${step#R}.sh"
  step_gate "$step" || { finish; return 1; }

  section "5 skip markers in the base gate output (N18)"
  python3 -I rust/tools/check_rules.py --out-markers rust/run/base.out --allow-skipped "$base_skips" | tee -a "$LOG" \
    | grep -q . && red "skip/xfail/ignored/zero-test markers in rust/run/base.out"
  check_skips "$step" rust/run/base.out

  if [ "$all" = "--all" ]; then
    section "6 replay of earlier step gates"
    for i in $(seq 1 $((n - 1))); do step_gate "$(printf 'R%02d' "$i")" || { finish; return 1; }; done
  fi
  finish
  return "$rc"
}

main "$@"; exit $?
