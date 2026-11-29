<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: claude-opus-5-5
Licensed under MIT License
-->

# native/ - optional C++ helper for ai-rex

C++17 source of `rex_native`, a small shared library that speeds up a few hot paths: JSON string escaping and
lookup, SSE `data:` line parsing, `grep` and `glob` over a folder tree. Python loads it with `ctypes` from
`ai_runtime_rex/core/native/` (`ai_runtime_rex/core/native/__init__.py`). **It is optional:** when no library is
found, or it fails to load, the same functions run in pure Python (`ai_runtime_rex/core/native/_fallback.py`) and
ai-rex works unchanged. Releases do not ship a built library.

## Files

| File | What |
|---|---|
| `rex_native.h`, `rex_native.cpp` | the library (C ABI, no third-party dependencies, `std::filesystem`) |
| `test_native.cpp` | C++ self-test (`ctest`, or `make test`) |
| `CMakeLists.txt` | build for Windows (MSVC, clang-cl, Ninja), Linux and macOS |
| `Makefile` | quick g++ build on Linux |
| `README-WINDOWS.md` | older detailed Windows build notes (Bulgarian) |

Machine-specific notes from 2025 (Windows 7 / 10 build machines) are kept in
[docs/history/native-BUILD-NOTES.md](../docs/history/native-BUILD-NOTES.md).

## Build

Both builds write the library next to the loader, into `ai_runtime_rex/core/native/`, under one of the names
the loader looks for: `librex_native.so`, `librex_native.dylib`, `rex_native.dll`, `librex_native.dll`.

Linux (g++):

```sh
cd native
make          # library + test binary
make test     # run the C++ self-test
```

Any platform (CMake 3.16+); on Windows run it from an "x64 Native Tools Command Prompt for VS":

```sh
cd native
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build --config Release
ctest --test-dir build -C Release --output-on-failure
```

With a multi-config generator (Visual Studio) the DLL may land in `ai_runtime_rex/core/native/Release/`; move it
one folder up. The library must match the Python architecture (64-bit Python needs the x64 build).

## Check from Python

From the repository root:

```sh
python -c "import ai_runtime_rex.core.native as n; print(n.backend(), n.NATIVE_AVAILABLE)"
python -m pytest -q tests/test_native.py tests/test_native_integration.py
```

`backend()` prints `native` when the library loaded, `python` when the fallback is in use.
