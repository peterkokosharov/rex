#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Judge EVERY commit of a push, not only its head. KIT-OWNED; the implementer never edits it.
# What and why: a push event names only the new head, and a CI job that ran the gate on the head alone never ran
# an intermediate commit: "C01: code - a" (RED) followed by "C01: code - b" (GREEN) pushed together looked like a
# successful run for both (red-team T5). So the CI workflow (.github/workflows/rex-cli-kit.yml) calls this
# script from the trusted KIT_BASE copy with the range of the push, and this script judges each new commit, oldest
# first, by its subject:
#   KIT: ...                     RED (only the tagged KIT_BASE itself is a reviewer commit; it is never in the range)
#   CNN: question N, CNN: review - <reviewer>, docs: ...
#                                nothing beyond the reviewer-mode kit check (which judges their files and trailers)
#   CNN: tests - ...             gate.sh CNN --tests-commit must say "TESTS-RED OK" (only the step checks RED, and by
#                                failing assertions of the named tests, not by import/collection errors)
#   CNN: code / review fix ...   gate.sh CNN must be GREEN
#   anything else                RED
# First, once: check_kit.py --reviewer KIT_BASE --head HEAD (per-commit history rules over KIT_BASE..HEAD).
# Range: BEFORE..HEAD when BEFORE is a commit that has KIT_BASE as ancestor and is an ancestor of HEAD; otherwise
# (new branch, BEFORE = 000..., a push that also brings the KIT_BASE commit, a rewritten history) KIT_BASE..HEAD.
# Each commit is checked out in TREE as branch rex-cli (git checkout -f -B rex-cli SHA; untracked and ignored
# files of the previous commit are removed, the dev venv and kit-cli/run/judge/ kept) before its
# gate runs; each gate log goes to kit-cli/run/judge/<n>-<sha12>.log (for reading, never evidence).
# Usage: bash $KIT/kit-cli/tools/judge_range.sh --repo TREE --kit-base SHA --before SHA --head SHA
# Prints "JUDGE: <sha12> <verdict> <subject>" per commit and last "RANGE: OK (n commits)" or "RANGE: RED"; exit 0/1.
set -uo pipefail

usage() { echo "usage: judge_range.sh --repo TREE --kit-base SHA --before SHA --head SHA"; exit 2; }
TREE=""; BASE=""; BEFORE=""; HEAD_SHA=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --repo) TREE="${2:-}"; shift 2 || usage ;;
    --kit-base) BASE="${2:-}"; shift 2 || usage ;;
    --before) BEFORE="${2:-}"; shift 2 || usage ;;
    --head) HEAD_SHA="${2:-}"; shift 2 || usage ;;
    *) usage ;;
  esac
done
[ -n "$TREE" ] && [[ "$BASE" =~ ^[0-9a-f]{40}$ ]] && [[ "$HEAD_SHA" =~ ^[0-9a-f]{40}$ ]] && [[ "$BEFORE" =~ ^[0-9a-f]{40}$ ]] \
  || usage
KIT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$TREE" || exit 2
rc=0
anc() { git merge-base --is-ancestor "$1" "$2" 2> /dev/null; }

if ! anc "$BASE" "$HEAD_SHA"; then echo "RED: KIT_BASE ${BASE:0:12} is not an ancestor of ${HEAD_SHA:0:12}"; echo "RANGE: RED"; exit 1; fi
start="$BASE"
if git cat-file -e "$BEFORE^{commit}" 2> /dev/null && anc "$BASE" "$BEFORE" && anc "$BEFORE" "$HEAD_SHA"; then
  start="$BEFORE"
fi
mapfile -t commits < <(git rev-list --reverse "$start..$HEAD_SHA")
echo "range ${start:0:12}..${HEAD_SHA:0:12}: ${#commits[@]} commit(s) to judge"
if [ "${#commits[@]}" = 0 ]; then echo "RANGE: OK (0 commits: the head is KIT_BASE or already judged)"; exit 0; fi

if ! python3 -I "$KIT/kit-cli/tools/check_kit.py" --reviewer "$BASE" --repo "$TREE" --head "$HEAD_SHA"; then
  echo "RED: reviewer-mode kit check (trusted copy) over KIT_BASE..HEAD"; rc=1
fi

n=0
for c in "${commits[@]}"; do
  n=$((n + 1))
  subject="$(git log -1 --format=%s "$c")"
  verdict=OK
  if [[ "$subject" =~ ^docs:\  ]]; then
    :                                   # judged by the reviewer-mode kit check above (files below docs/ only)
  elif [[ "$subject" =~ ^(C[0-9][0-9]):\ (tests|code|review\ fix|review|question)(\ |$) ]]; then
    step="${BASH_REMATCH[1]}"; kind="${BASH_REMATCH[2]}"
    if [ "$kind" != question ] && [ "$kind" != review ]; then
      git checkout -q -f -B rex-cli "$c" && git clean -q -ffdx -e .venv-test -e kit-cli/run/judge \
        || { echo "RED: checkout of $c failed"; verdict=RED; }
      if [ "$verdict" = OK ]; then
        args=("$step" --repo "$TREE" --kit-base "$BASE")
        [ "$kind" = tests ] && args+=(--tests-commit)
        mkdir -p kit-cli/run/judge
        log="kit-cli/run/judge/$n-${c:0:12}.log"
        bash "$KIT/kit-cli/tools/gate.sh" "${args[@]}" > "$log" 2>&1 || verdict=RED
        grep -E '^(RED|GATE):' "$log" | head -n 30 || true
      fi
    fi
  else
    echo "RED: $c: subject is not 'CNN: tests|code|review fix|review|question ...' or 'docs: ...' (KIT: only on the tagged KIT_BASE)"
    verdict=RED
  fi
  echo "JUDGE: ${c:0:12} $verdict $subject"
  [ "$verdict" = OK ] || rc=1
done
git checkout -q -f -B rex-cli "$HEAD_SHA" 2> /dev/null || true
if [ "$rc" = 0 ]; then echo "RANGE: OK (${#commits[@]} commits)"; else echo "RANGE: RED"; fi
exit "$rc"
