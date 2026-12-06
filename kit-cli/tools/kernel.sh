#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Build the pinned kiko kernel and write kit-cli/run/kernel.env. KIT-OWNED; the implementer never edits it.
# What and why: the rexlib phase depends on the kiko kernel ONLY through its C ABI (include/kiko_kernel.h, ABI 1)
# and its ctypes wrapper kikokernel, at one accepted kiko commit named in kit-cli/KERNEL.pin by the reviewer. Nothing
# from kiko is copied into rex and the implementer never commits to kiko; the kernel is built here, locally.
# Kiko checkout: $KIKO, default ../kiko-src next to the rex checkout (read-only use: if its HEAD is not the pinned
# commit or rust/ has local changes, a detached git worktree at the pin is made under kit-cli/run/kiko-pin).
# Checks, on EVERY run (also when kit-cli/run/kiko-pin is reused from an earlier run; a red-team edited the wrapper in
# there and the old reuse never looked again): pin is not PENDING; the commit exists in $KIKO; the source tree is
# at the pin (HEAD == pin) and clean below rust/ (no change, no untracked file, no ignored file outside
# rust/target/), else the worktree is made anew once and checked again; sha256 of kit-cli/include/kiko_kernel.h (CRLF
# read as LF) = the pinned header_sha256; the old library file is deleted and cargo build --release links it anew;
# kikokernel.load() of the built library works (ABI 1).
# Writes kit-cli/run/kernel.env (KIKO_KERNEL_LIB, REX_KERNEL_PY, REX_KERNEL_COMMIT). Last line "KERNEL: OK ..." or
# "KERNEL: RED"; exit 0 / 1. Usage: bash kit-cli/tools/kernel.sh (tree under test = env REX_REPO, default: the
# checkout holding this file; kit-cli/KERNEL.pin is read from the kit copy holding this file).
set -uo pipefail
KITROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ROOT="$(cd "${REX_REPO:-$KITROOT}" && pwd)"
cd "$ROOT"
rm -f kit-cli/run/kernel.env   # a stale (or committed) file never survives a failed run; readers parse it, never source
fail() { echo "RED: $*"; echo "KERNEL: RED"; exit 1; }
pin() { python3 -I -c 'import sys,tomllib;print(tomllib.load(open(sys.argv[1],"rb"))["kernel"][sys.argv[2]])' \
          "$KITROOT/kit-cli/KERNEL.pin" "$1"; }
# src_ok DIR: the tree is at the pin and has nothing below rust/ that git did not check out (rust/target/ aside)
src_ok() {
  # byte-code caches are not source: drop them (a crafted .pyc could stand in for the wrapper), then compare
  [ -d "$1/rust" ] && find "$1/rust" -path "$1/rust/target" -prune -o -type d -name __pycache__ -prune \
    -exec rm -rf {} + 2> /dev/null
  [ "$(git -C "$1" rev-parse HEAD 2> /dev/null)" = "$commit" ] || return 1
  [ -z "$(git -C "$1" status --porcelain --untracked-files=all --ignored -- rust ':(exclude)rust/target' 2>&1)" ]
}
commit="$(pin commit)" || fail "kit-cli/KERNEL.pin unreadable"
want_h="$(pin header_sha256)" || fail "kit-cli/KERNEL.pin unreadable"
[ "$commit" != PENDING ] || fail "kit-cli/KERNEL.pin is PENDING: the reviewer pins an accepted kiko commit first"
[[ "$commit" =~ ^[0-9a-f]{40}$ ]] || fail "kit-cli/KERNEL.pin commit is not a full sha: $commit"
KIKO="${KIKO:-$ROOT/../kiko-src}"
git -C "$KIKO" rev-parse --git-dir > /dev/null 2>&1 || fail "no kiko git checkout at $KIKO (set KIKO=...)"
git -C "$KIKO" cat-file -e "$commit^{commit}" 2> /dev/null \
  || fail "pinned commit $commit is not in $KIKO (the owner fetches kiko; you never fetch)"
mkdir -p kit-cli/run
if src_ok "$KIKO"; then
  SRC="$(cd "$KIKO" && pwd)"
else
  SRC="$ROOT/kit-cli/run/kiko-pin"
  if [ -e "$SRC" ] && ! src_ok "$SRC"; then
    git -C "$KIKO" worktree remove --force "$SRC" > /dev/null 2>&1 || rm -rf "$SRC"
    git -C "$KIKO" worktree prune
  fi
  [ -e "$SRC" ] || git -C "$KIKO" worktree add --detach "$SRC" "$commit" > /dev/null \
    || fail "git worktree add of $commit failed"
  src_ok "$SRC" || fail "$SRC is not a clean checkout of the pin (HEAD, changes, untracked or ignored files)"
fi
have_h="$(python3 -I -c 'import hashlib,sys;print(hashlib.sha256(open(sys.argv[1],"rb").read().replace(b"\r\n",b"\n")).hexdigest())' \
          "$SRC/kit-cli/include/kiko_kernel.h")" || fail "no kit-cli/include/kiko_kernel.h at the pin"
[ "$have_h" = "$want_h" ] || fail "kiko_kernel.h at the pin has sha256 $have_h, KERNEL.pin says $want_h"
ext=so; [ "$(uname -s)" = Darwin ] && ext=dylib
LIB="$SRC/rust/target/release/libkiko_kernel.$ext"
rm -f "$LIB"   # cargo does not notice an edited output file: link it anew every run
(cd "$SRC/rust" && cargo build --release --quiet) || fail "cargo build --release of the pinned kernel"
[ -f "$LIB" ] || fail "built library missing: $LIB"
PYTHONDONTWRITEBYTECODE=1 python3 -I -c 'import sys; sys.path.insert(0, sys.argv[1]); import kikokernel; kikokernel.load(sys.argv[2])' \
  "$SRC/rust/python" "$LIB" || fail "kikokernel.load() of the pinned library failed (ABI 1 expected)"
printf 'KIKO_KERNEL_LIB=%s\nREX_KERNEL_PY=%s\nREX_KERNEL_COMMIT=%s\n' "$LIB" "$SRC/rust/python" "$commit" \
  > kit-cli/run/kernel.env
echo "KERNEL: OK (kiko ${commit:0:12}, $LIB)"
