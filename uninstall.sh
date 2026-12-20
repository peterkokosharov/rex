#!/bin/sh
# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
#
# Remove ai-rex from Linux, macOS or FreeBSD: the install folder, its wrappers in ~/.local/bin, and (after one y/N
# question, default N) the traces older installs left in the home folder. POSIX sh only.
#
#   ./uninstall.sh [DEST]          DEST default: ~/.local/share/ai-rex
#   options: --bin-dir DIR (default ~/.local/bin), --yes (no question), --legacy-only (keep DEST, only old traces)
#
# Removed only after the question: ~/.config/ai-rex, ~/.cache/ai-rex, ~/.local/state/ai-rex, ~/.ai-rex, an older
# ~/.local/share/ai-rex, and ~/.local/bin/ai-rex, ai-rex-acp, rx only when their content shows they run ai-rex.
# Docker images are listed, never removed. Without python3: rm -rf DEST and the wrapper by hand.
set -eu

here="$(cd "$(dirname "$0")" && pwd)"
dest=""
bin_dir="${HOME}/.local/bin"
legacy="ask"
only=""

usage() {
    sed -n '9,10p' "$here/uninstall.sh" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --yes) legacy="yes" ;;
        --legacy-only) only="--legacy-only" ;;
        --bin-dir)
            [ $# -ge 2 ] || { echo "uninstall.sh: --bin-dir needs a folder" >&2; exit 2; }
            bin_dir="$2"
            shift ;;
        --bin-dir=*) bin_dir="${1#--bin-dir=}" ;;
        -h|--help) usage; exit 0 ;;
        -*) echo "uninstall.sh: unknown option $1" >&2; usage >&2; exit 2 ;;
        *)
            [ -z "$dest" ] || { echo "uninstall.sh: only one install folder, got '$dest' and '$1'" >&2; exit 2; }
            dest="$1" ;;
    esac
    shift
done
[ -n "$dest" ] || dest="${HOME}/.local/share/ai-rex"

if ! command -v python3 >/dev/null 2>&1; then
    if [ -n "$only" ]; then
        echo "uninstall.sh: python3 not found; the old-trace check needs it" >&2
        exit 1
    fi
    # Fallback without Python: the folder's own uninstall.sh removes the wrapper and the folder.
    if [ -f "$dest/uninstall.sh" ] && [ -f "$dest/.ai-rex-install" ]; then
        exec sh "$dest/uninstall.sh"
    fi
    echo "uninstall.sh: python3 not found and $dest holds no ai-rex install" >&2
    exit 1
fi

set -- --uninstall "$dest" --bin-dir "$bin_dir" --legacy "$legacy"
[ -n "$only" ] && set -- "$@" "$only"
exec python3 -I "$here/scripts/install_ai_rex.py" "$@"
