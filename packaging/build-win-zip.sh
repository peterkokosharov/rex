#!/bin/bash
# Build the Windows x64 zip for ai-rex with pkgkit: dist/ai-rex-<ver>-win-x64.zip
# Optional: x86_64-w64-mingw32-g++ (MINGW_CXX) cross-builds rex_native.dll into the payload; without it the pure
# Python fallback is used. Usage: ./packaging/build-win-zip.sh   (PYTHON=... to choose the interpreter, 3.12+)
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DIST="$ROOT/dist"
PYTHON="${PYTHON:-python}"
CXX="${MINGW_CXX:-x86_64-w64-mingw32-g++}"
EXTRA=()

if command -v "$CXX" >/dev/null 2>&1; then
    mkdir -p "$DIST/native"
    echo "==> Cross-building rex_native.dll"
    "$CXX" -std=c++17 -O2 -shared -static-libgcc -static-libstdc++ -pthread \
        "$ROOT/native/rex_native.cpp" -o "$DIST/native/rex_native.dll"
    EXTRA+=(--extra "$DIST/native/rex_native.dll=ai_runtime_rex/core/native/rex_native.dll")
    for dll in libwinpthread-1.dll libstdc++-6.dll libgcc_s_seh-1.dll; do
        candidate="$("$CXX" -print-file-name="$dll" 2>/dev/null || true)"
        if [ -n "$candidate" ] && [ -f "$candidate" ]; then
            EXTRA+=(--extra "$candidate=$dll")
            echo "   included $dll"
        fi
    done
else
    echo "==> $CXX not found: building without rex_native.dll (pure Python fallback)"
fi

# add_extras SCRIPT STAGE: unpack a toolkit into STAGE and add its pkgkit --extra values. The script's output is read
# into a variable first: a failing script stops the build (a process substitution would hide the failure).
add_extras() {
    local script="$1" stage="$2" out ex
    rm -rf "$stage"
    out="$("$PYTHON" -I "$ROOT/scripts/$script" extras "$stage")" || { echo "build failed: $script" >&2; exit 1; }
    [ -n "${out//[[:space:]]/}" ] || { echo "build failed: $script printed no files" >&2; exit 1; }
    while IFS= read -r ex; do
        ex="${ex//[[:cntrl:]]/}"  # Windows python prints CRLF
        [ -n "$ex" ] && EXTRA+=(--extra "$ex")
    done <<< "$out"
    return 0
}

# kikolib: the pinned PyPI wheel (downloaded once into build/kikolib-wheel), unpacked to the payload top level
echo "==> Unpacking the pinned kikolib wheel"
add_extras kikolib_wheel.py "$DIST/kikolib-stage"

# py_vision_free (the toolkit of "rex cli"): a local copy (scripts/pyvision_local.py), never downloaded
echo "==> Unpacking py_vision_free"
add_extras pyvision_local.py "$DIST/pyvision-stage"

"$PYTHON" -I "$ROOT/packaging/vendor/pkgkit/build.py" --root "$ROOT" --app "$ROOT/packaging/app.toml" \
    --out "$DIST" "${EXTRA[@]}"
