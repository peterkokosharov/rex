#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# The gate for one rex CLI step (kit-cli/STEPS.md). KIT-OWNED; the implementer never edits it. Adapted from the
# rexlib kit's gate (kept unchanged at 9d20585), which came from the kiko lib kit.
# Usage (on branch rex-cli only):  bash kit-cli/tools/gate.sh C01                  one step
#                                   bash kit-cli/tools/gate.sh C08 --all            plus every earlier gate
#                                   bash kit-cli/tools/gate.sh C01 --tests-commit   a tests commit (must be RED)
#                                   bash kit-cli/tools/gate.sh C00 --branch-only    only section 0 (kit selftest)
#   CI (trusted copy of the kit at KIT_BASE, checking the pushed tree):
#                                   bash $KIT/kit-cli/tools/gate.sh C01 --repo $TREE --kit-base $KIT_BASE
# KIT = the kit copy this file belongs to (its STEPS.md, budgets.toml, kit.toml, KIT.sha256, tools and
# kit-cli/lib/check.sh are used); TREE = the checkout under test (--repo, default: the same checkout). Python tools
# get REX_REPO=TREE.
# Runs: 0 branch and step allowed (kit-cli/tools/kitconf.py branch-check: the step range and the proof mode of
# kit-cli/kit.toml: a proof step only on a proof branch, only proof steps there, real steps only on rex-cli; a
# refused step stops the gate RED at once); then, BEFORE any executor code runs, it freezes its inputs in memory:
# the check ids and "(kit)" ids of the step(s) from KIT's STEPS.md, the [skips] allow-lists and [base]
# pytest_skipped_max and [mutants] seconds from KIT's budgets.toml, the quarantine count (KIT's quarantine.toml), the text of each
# kit-cli/gates/cNN.sh of TREE, and a sha256 digest of
# every kit file of TREE and of every file of KIT. 1 kit unchanged + commit rules (check_kit.py; with --kit-base
# also reviewer mode against that base), 2 the rex base gate (base-gate.sh) and its pass counts against
# baseline-counts.json, 3 rules (check_rules.py), 4 the step gate: the "(kit)" ids are run here; the frozen cNN.sh
# text runs from memory (bash -c) with its `source kit-cli/lib/check.sh` line pointed at KIT's check.sh and a random
# nonce on fd 3; every other id needs exactly one `check` line and one OK line carrying the right token, and the
# number of token-signed OK lines must equal the number of check lines, 5 no skip/xfail/ignored/zero-test marker in
# any test output (N18), 6 SKIPPED lines only from the step's frozen allow-list (N15). After every run of executor
# code and at the end both digests are compared with the ones taken at the start: a kit file changed during the run
# = RED. A SKIP is never a pass.
# Every checker's verdict is its EXIT CODE (`if ! cmd; then red; fi`; never `cmd | grep -q . && red`, which
# `set -o pipefail` silently turns off). The evidence the reviewer trusts is the owner's run and the CI run of
# .github/workflows/rex-cli-kit.yml plus reviewer mode and the diff, not kit-cli/run/ logs.
# Full log: kit-cli/run/gate-$STEP.log. Last line: "GATE: GREEN" or "GATE: RED".
# The script is functions plus one last line, all parsed before main runs, so editing this file during a run
# changes nothing in that run. PATH is frozen first thing (freeze_path): system dirs only (on Windows Git Bash also
# the folder of the python3 found at start, HANDOFF.md section 7).

red() { echo "RED: $*" | tee -a "$LOG"; rc=1; other_rc=1; }
# sred: a RED that a correct "CNN: tests" commit is expected to show (its step checks fail, a kit id of the step is
# not built yet, base-gate pass counts may drop); every other RED (red) also fails a tests commit.
sred() { echo "RED: $*" | tee -a "$LOG"; rc=1; step_rc=1; }
section() { echo "== $*" | tee -a "$LOG"; }

# verdict DESC CMD...: run a kit checker, show and log its output, RED if it exits non-zero. The exit code is the
# verdict (a pipe into grep would lose it under pipefail).
verdict() {
  local desc="$1" out vrc
  shift
  out="$("$@" 2>&1)"
  vrc=$?
  [ -z "$out" ] || printf '%s\n' "$out" | tee -a "$LOG"
  if [ "$vrc" != 0 ]; then red "$desc"; return 1; fi
  return 0
}

# kit_digest: one sha256 over every file below KIT_PATHS (in TREE) and below KIT (frozen lists); coreutils only.
kit_digest() {
  local p
  {
    for p in "${KIT_PATHS[@]}"; do
      [ -e "$p" ] || continue
      find "$p" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' -print0
    done
    [ "$KIT" = "$ROOT" ] || find "$KIT" -type f ! -path '*/__pycache__/*' ! -name '*.pyc' ! -path "$KIT/.git/*" -print0
  } | sort -zu | xargs -0 -r sha256sum | sha256sum | cut -c1-64
}

# same_digest WHEN: RED (and false) if a kit file or a frozen gate script changed since the start.
same_digest() {
  [ "$(kit_digest)" = "$DIGEST0" ] && return 0
  red "a kit file or gate script was changed while the gate ran ($1): the run proves nothing"
  return 1
}

finish() {
  same_digest "at the end" || true
  if [ -n "${TESTS:-}" ]; then
    # tests commit (--tests-commit): the run is right only if nothing but the step's own checks is RED, and those
    # checks are RED because the named tests FAILED (assertions), not because they errored (tests_red)
    if [ "$other_rc" = 0 ] && [ "$step_rc" = 1 ] && [ "$tests_ok" = 1 ]; then
      echo "GATE: TESTS-RED OK (only the step checks are RED, by failing assertions)" | tee -a "$LOG"; rc=0
    else
      echo "GATE: TESTS-RED NOT OK (other RED=$other_rc, step RED=$step_rc, assertion RED=$tests_ok)" | tee -a "$LOG"
      rc=1
    fi
    return 0
  fi
  if [ "$rc" = 0 ]; then echo "GATE: GREEN" | tee -a "$LOG"; else echo "GATE: RED" | tee -a "$LOG"; fi
}

# tests_red CNN: for a tests commit, every pytest check line of the step must have failed by assertion: check.sh
# (REX_CHECK_TESTS=1) prints "RED-BY-ASSERT: <id> <token>" only when the runner-written JUnit file of that line
# (kit-cli/tools/run_pytest.py, from HMAC-signed records) holds exactly the named tests, at least one <failure> of type
# builtins.AssertionError, no other failure type, no <error> (import, syntax, collection, fixture errors), no skip
# (check_junit.py --red-by-assertion). The line carries sha256(nonce:<id>:assert), so no test output can forge it.
tests_red() {
  local s="$1" ids id out
  out="kit-cli/run/c${s#C}.out"
  ids=$(printf '%s\n' "${GTEXT[$s]}" | sed -n 's/^check \(C[0-9][0-9]\.[0-9][0-9]*\) -- python3 .*/\1/p' | tr '\n' ' ')
  tests_ok=0
  if [ -z "${ids// /}" ]; then
    echo "tests commit: no pytest check line (only kit lines): the RED cannot be told apart" | tee -a "$LOG"
    [ "$step_rc" = 1 ] && tests_ok=1
    return 0
  fi
  tests_ok=1
  for id in $ids; do
    if grep -qx "RED-BY-ASSERT: $id $(token "$id:assert")" "$out"; then
      echo "TESTS-RED: $id fails by assertion" | tee -a "$LOG"
    else
      echo "RED: tests commit: $id is RED for another reason than failing assertions (see $out: grep tests-red)" \
        | tee -a "$LOG"
      tests_ok=0
    fi
  done
}

token() { printf '%s' "$NONCE:$1" | sha256sum | cut -c1-16; }

# freeze_path: system dirs (root-owned) only; nothing from the caller's PATH. Windows Git Bash has no python3 and
# no git there: /mingw64/bin and the folder of the python3 found at start are appended (after the system dirs).
freeze_path() {
  local py
  py="$(command -v python3 2> /dev/null || true)"
  PATH="/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin"
  case "$(uname -s 2> /dev/null)" in
    MINGW*|MSYS*|CYGWIN*) PATH="$PATH:/mingw64/bin"; [ -z "$py" ] || PATH="$PATH:$(dirname "$py")" ;;
  esac
  export PATH
  hash -r
}

# kit_check ID: the checks gate.sh runs itself (STEPS.md "(kit)"); exit 0 only when they pass.
kit_check() {
  local id="$1"
  case "$id" in
    *) echo "gate.sh has no kit check for $id"; return 1 ;;
  esac
}

# step_gate CNN: kit checks + the frozen cNN.sh text; every id of STEPS.md needs its (token-signed) OK line.
step_gate() {
  local s="$1" g out id kits want text declared ndecl nok=0 kitok=" "
  g="kit-cli/gates/c${s#C}.sh"; out="kit-cli/run/c${s#C}.out"; : > "$out"
  text="${GTEXT[$s]}"; want="${WANT[$s]}"; kits=" ${KITS[$s]} "
  [ -n "$text" ] || { red "$g missing"; return 0; }
  [ -n "${want// /}" ] || red "no check ids for $s in kit-cli/STEPS.md"
  for id in ${KITS[$s]}; do
    if kit_check "$id" >> "$out" 2>&1; then kitok="$kitok$id "; echo "KIT-OK: $id" >> "$out"; fi
  done
  # the gate's own `source kit-cli/lib/check.sh` line (G1: exactly that line) uses KIT's check.sh, not TREE's
  if [ -n "${TESTS:-}" ]; then export REX_CHECK_TESTS=1; fi
  bash -c "${text//$'\n'source kit-cli\/lib\/check.sh$'\n'/$'\n'source \"\$REX_KIT_DIR/kit-cli/lib/check.sh\"$'\n'}" "$g" \
    3<<< "$NONCE" >> "$out" 2>&1 || sred "$g failed (see $out)"
  cat "$out" >> "$LOG"
  same_digest "after $g" || return 1
  if grep -q 'NOT IMPLEMENTED' "$out"; then red "$g is not implemented yet"; fi
  declared=$(printf '%s\n' "$text" | sed -n 's/^check \(C[0-9][0-9]\.[0-9][0-9]*\) -- .*/\1/p')
  ndecl=$(printf '%s' "$declared" | grep -c . || true)
  for id in $want; do
    case "$kits" in
      *" $id "*) case "$kitok" in *" $id "*) ;; *) sred "$s: kit check $id failed" ;; esac; continue ;;
    esac
    grep -qx "$id" <<< "$declared" || { red "$g has no line 'check $id -- <command>'"; continue; }
    if grep -qx "OK: $id $(token "$id")" "$out"; then nok=$((nok + 1)); else sred "$s: no 'OK: $id' from check.sh"; fi
  done
  for id in $declared; do
    case " $want " in *" $id "*) case "$kits" in *" $id "*) red "$g checks kit id $id itself" ;; esac ;;
                      *) red "$g checks $id, which is not a check id of $s in kit-cli/STEPS.md" ;; esac
  done
  [ "$nok" = "$ndecl" ] || sred "$g: $ndecl check lines but $nok token-signed OK lines (a check did not run or failed)"
  grep -qx "CHECKS: DONE $(token DONE)" "$out" || sred "$g: check_done did not run to its end"
  verdict "skip markers in $out" python3 -I "$KIT/kit-cli/tools/check_rules.py" --out-markers "$out" || true
  check_skips "$s" "$out"
  check_mutation_time "$s" "$out"
  return 0
}

# check_mutation_time CNN FILE: the seconds of every "MUTANTS: ..." line of the step (mutants.py prints its own run
# time) summed, against the frozen [mutants] budget of the step (cNN_seconds, else default_seconds; plan 4.4: the
# budget is never raised, logic moves into a pure helper instead). check.sh relays the line as "  | MUTANTS: ...";
# a missing line (mutants.py died: its check is RED anyway) or a forged extra line can only lower or add time.
check_mutation_time() {
  local s="$1" f="$2" took
  [[ "${MUT_BUDGET[$s]:-}" =~ ^[0-9]+$ ]] || { red "$s: no frozen [mutants] budget (kit-cli/budgets.toml)"; return 0; }
  took=$(grep -oE '^  [|] MUTANTS: (OK|RED) \([0-9]+ problems, [0-9.]+s\)' "$f" | sed -E 's/.*, ([0-9.]+)s\)$/\1/' \
    | awk '{t += $1} END {printf "%d", t + 0.999}')
  echo "MUTATION TIME: $s ${took}s of ${MUT_BUDGET[$s]}s (kit-cli/budgets.toml [mutants])" | tee -a "$LOG"
  [ "$took" -le "${MUT_BUDGET[$s]}" ] || red "$s: the mutation gate took ${took}s, over the budget of" \
    "${MUT_BUDGET[$s]}s (kit-cli/budgets.toml [mutants]; never raise it: move logic into a pure helper, plan 4.4)"
}

# check_skips CNN FILE: every "SKIPPED: x" in FILE must be in the frozen [skips] allow-list of CNN.
check_skips() {
  local s="$1" f="$2" line
  while IFS= read -r line; do
    grep -qxF "${line#*SKIPPED: }" <<< "${SKIPS[$s]:-}" || red "not allowed for $s: $line"
  done < <(grep -oE 'SKIPPED: .*' "$f" || true)
}

# parse_args ARGS: STEP, ALL, REPO_ARG, KIT_BASE_ARG (exit 2 on anything else).
parse_args() {
  STEP="${1:-}"; ALL=""; REPO_ARG=""; KIT_BASE_ARG=""; TESTS=""; BRANCH_ONLY=""
  [[ "$STEP" =~ ^C[0-9][0-9]$ ]] || return 2
  shift
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --all) ALL=--all; shift ;;
      --tests-commit) TESTS=1; shift ;;
      --branch-only) BRANCH_ONLY=1; shift ;;
      --repo) [ "$#" -ge 2 ] || return 2; REPO_ARG="$2"; shift 2 ;;
      --kit-base) [[ "${2:-}" =~ ^[0-9a-f]{40}$ ]] || return 2; KIT_BASE_ARG="$2"; shift 2 ;;
      *) return 2 ;;
    esac
  done
}

# freeze_inputs: everything the gate needs from KIT, plus the cNN.sh texts of TREE, before executor code runs.
freeze_inputs() {
  local s i name extra=()
  STEPS="$STEP"
  # --all: every earlier real step (C01..); proof steps are never replayed
  if [ "$ALL" = "--all" ]; then for i in $(seq 1 $((N - 1))); do STEPS="$STEPS $(printf 'C%02d' "$i")"; done; fi
  declare -gA WANT KITS SKIPS GTEXT MUT_BUDGET
  for s in $STEPS; do
    WANT[$s]=$(sed -n "/^## $s /,/^## C[0-9]/p" "$KIT/kit-cli/STEPS.md" | grep -oE "\[$s\.[0-9]+\]" | tr -d '[]' | sort -u | tr '\n' ' ' | sed 's/ *$//')
    KITS[$s]=$(sed -n "/^## $s /,/^## C[0-9]/p" "$KIT/kit-cli/STEPS.md" | grep -oE "^- \[$s\.[0-9]+\] \(kit\)" | grep -oE "$s\.[0-9]+" | tr '\n' ' ' | sed 's/ *$//')
    SKIPS[$s]=$(python3 -I -c "import tomllib,sys;print('\n'.join(tomllib.load(open(sys.argv[2],'rb'))['skips'].get(sys.argv[1],[])))" "$s" "$KIT/kit-cli/budgets.toml")
    MUT_BUDGET[$s]=$(python3 -I -c "import tomllib,sys;m=tomllib.load(open(sys.argv[2],'rb'))['mutants'];print(int(m.get(sys.argv[1],m['default_seconds'])))" "c${s#C}_seconds" "$KIT/kit-cli/budgets.toml" | tr -d '\r')
    [[ "${MUT_BUDGET[$s]}" =~ ^[0-9]+$ ]] || { red "kit-cli/budgets.toml [mutants] unreadable for $s"; return 1; }
    GTEXT[$s]=""
    if [ -f "kit-cli/gates/c${s#C}.sh" ]; then GTEXT[$s]="$(cat "kit-cli/gates/c${s#C}.sh"; echo x)"; GTEXT[$s]="${GTEXT[$s]%x}"; fi
  done
  BASE_SKIPS=$(python3 -I -c "import tomllib,sys;print(tomllib.load(open(sys.argv[1],'rb'))['base']['pytest_skipped_max'])" "$KIT/kit-cli/budgets.toml")
  # the number of tests base-gate.sh deselects on this platform (kit-cli/quarantine.toml of KIT)
  QUAR_N=$(python3 -I "$KIT/kit-cli/tools/quarantine.py" count | tr -d '\r') || { red "kit-cli/quarantine.toml unreadable or malformed"; return 1; }
  # kit paths: kit-cli/kit.toml [paths] kit_dirs, kit_files, forbidden (no spaces in them), plus KIT.sha256
  KIT_PATHS=(kit-cli/kit.toml)
  for i in kit_dirs kit_files forbidden; do
    name="$(python3 -I "$KIT/kit-cli/tools/kitconf.py" get paths "$i")" || { red "kit-cli/kit.toml unreadable"; return 1; }
    read -r -a extra <<< "$name"; KIT_PATHS+=("${extra[@]}")
  done
  while read -r _ name; do KIT_PATHS+=("$name"); done < <(grep -vE '^(#|$)' "$KIT/kit-cli/KIT.sha256")
  for s in $STEPS; do KIT_PATHS+=("kit-cli/gates/c${s#C}.sh"); done
  DIGEST0="$(kit_digest)"
  NONCE="$(head -c 16 /dev/urandom | od -An -tx1 | tr -d ' \n')"
}

main() {
  freeze_path
  set -uo pipefail
  local branch i kit_args=()
  parse_args "$@" || { echo "usage: gate.sh CNN [--all] [--tests-commit] [--branch-only] [--repo PATH] [--kit-base SHA]"; return 2; }
  [ -z "$TESTS" ] || [ -z "$ALL" ] || { echo "gate.sh: --tests-commit and --all do not mix"; return 2; }
  N=$((10#${STEP#C}))
  KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  ROOT="$(cd "${REPO_ARG:-$KIT}" && pwd)" || return 2
  cd "$ROOT" || return 2
  export REX_REPO="$ROOT" REX_KIT_DIR="$KIT"
  export REX_PY="${REX_PY:-$ROOT/.venv-test/bin/python}"
  mkdir -p kit-cli/run
  LOG="kit-cli/run/gate-$STEP.log"; : > "$LOG"
  rc=0; other_rc=0; step_rc=0; tests_ok=0

  section "0 branch and step"
  branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?')"
  # step range and proof mode come from kit-cli/kit.toml (kitconf.py); any failure to decide = refused
  if ! python3 -I "$KIT/kit-cli/tools/kitconf.py" branch-check "$branch" "$STEP" 2>&1 | tee -a "$LOG"; then
    red "step $STEP refused on branch $branch"
    echo "GATE: RED" | tee -a "$LOG"; return 1
  fi
  if [ -n "$BRANCH_ONLY" ]; then
    echo "GATE: RED (--branch-only: section 0 passed, nothing else ran; never a gate result)" | tee -a "$LOG"
    return 1
  fi

  freeze_inputs || { finish; return 1; }

  section "1 kit files unchanged, commit rules"
  [ -z "$KIT_BASE_ARG" ] || kit_args=(--base "$KIT_BASE_ARG")
  verdict "kit changed or commit rules broken" python3 -I "$KIT/kit-cli/tools/check_kit.py" "${kit_args[@]}" || true
  if [ -n "$KIT_BASE_ARG" ]; then
    verdict "reviewer-mode kit check against KIT_BASE ${KIT_BASE_ARG:0:12}" \
      python3 -I "$KIT/kit-cli/tools/check_kit.py" --reviewer "$KIT_BASE_ARG" --repo "$ROOT" || true
  fi

  section "2 rex base gate (base-gate.sh)"
  bash "$KIT/kit-cli/tools/base-gate.sh" > kit-cli/run/base.out 2>&1 || red "base gate: see kit-cli/run/base.out (grep RED:)"
  cat kit-cli/run/base.out >> "$LOG"; grep -E '^RED:' kit-cli/run/base.out | head -n 20 || true
  same_digest "after the base gate" || { finish; return 1; }
  if ! python3 -I "$KIT/kit-cli/tools/check_rules.py" --counts 2>&1 | tee -a "$LOG"; then
    if [ -n "$TESTS" ]; then sred "base gate pass counts (JUnit) below kit-cli/baseline-counts.json (allowed in a tests commit)"
    else red "base gate pass counts (JUnit) below kit-cli/baseline-counts.json"; fi
  fi

  section "3 rules"
  verdict "rules (grep '^RED' kit-cli/run/gate-$STEP.log)" python3 -I "$KIT/kit-cli/tools/check_rules.py" --step "$STEP" \
    || true

  section "4 step gate kit-cli/gates/c${STEP#C}.sh"
  step_gate "$STEP" || { finish; return 1; }
  [ -z "$TESTS" ] || tests_red "$STEP"

  section "5 skip markers in the base gate output (N18)"
  verdict "skip/xfail/ignored/zero-test markers in kit-cli/run/base.out" \
    python3 -I "$KIT/kit-cli/tools/check_rules.py" --out-markers kit-cli/run/base.out --allow-skipped "$BASE_SKIPS" \
    --quarantined "$QUAR_N" || true
  check_skips "$STEP" kit-cli/run/base.out

  if [ "$ALL" = "--all" ]; then
    section "6 replay of earlier step gates"
    for i in $(seq 1 $((N - 1))); do step_gate "$(printf 'C%02d' "$i")" || { finish; return 1; }; done
  fi
  finish
  return "$rc"
}

main "$@"; exit $?
