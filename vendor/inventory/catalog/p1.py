# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""P1 rows: C/C++, Rust, Go, JVM languages, JS, .NET, scripting languages, other languages,
native and language debuggers/servers, analysis, profilers, docs, cloud, databases, editors.

Most rows are PATH-only with a version command; well-known folders are added only where cheap
and common. Sample outputs are from memory, not verified on a machine (see ``live`` for the few
that were)."""

from __future__ import annotations

from .p0_more import HOME, PF, S
from .spec import ToolSpec as T

C_FAMILY = (
    S("gcc", "compiler", "gcc (GCC) 14.2.0", "14.2.0", tags=("c", "gnu"), tier="P1",
      win=("{SystemDrive}/msys64/ucrt64/bin/gcc.exe", "{SystemDrive}/mingw64/bin/gcc.exe"), lin=("/usr/bin/gcc",)),
    S("g++", "compiler", "g++ (Ubuntu 13.2.0-23ubuntu4) 13.2.0", "13.2.0", tags=("c++", "gnu"), tier="P1",
      win=("{SystemDrive}/msys64/ucrt64/bin/g++.exe",), lin=("/usr/bin/g++",)),
    S("clang", "compiler", "clang version 19.1.3\nTarget: x86_64-pc-windows-msvc", "19.1.3", tags=("c", "llvm"), tier="P1",
      win=(f"{PF}/LLVM/bin/clang.exe",), lin=("/usr/bin/clang",), mac=("/opt/homebrew/opt/llvm/bin/clang",)),
    S("clang++", "compiler", "clang version 19.1.3", "19.1.3", tags=("c++", "llvm"), tier="P1",
      win=(f"{PF}/LLVM/bin/clang++.exe",), lin=("/usr/bin/clang++",)),
    S("cmake", "build", "cmake version 3.31.0\n\nCMake suite maintained", "3.31.0", tier="P1",
      win=(f"{PF}/CMake/bin/cmake.exe",), lin=("/usr/bin/cmake",), mac=("/Applications/CMake.app/Contents/bin/cmake",)),
    S("ninja", "build", "1.12.1", "1.12.1", tier="P1"),
    S("meson", "build", "1.6.0", "1.6.0", tier="P1"),
    S("gdb", "debug", "GNU gdb (GDB) 15.2", "15.2", tags=("native",), tier="P1"),
    S("lldb", "debug", "lldb version 19.1.3", "19.1.3", tags=("native",), tier="P1"),
    S("clangd", "lsp", "clangd version 19.1.2 (https://github.com/llvm/llvm-project)", "19.1.2", tags=("c", "c++"), tier="P1"),
    S("clang-tidy", "analysis", "LLVM version 19.1.3", "19.1.3", tier="P1"),
    S("clang-format", "analysis", "clang-format version 19.1.3", "19.1.3", tier="P1"),
    S("cppcheck", "analysis", "Cppcheck 2.16.0", "2.16.0", tier="P1"),
    S("valgrind", "profile", "valgrind-3.23.0", "3.23.0", tier="P1"),
    S("strace", "trace", "strace -- version 6.11", "6.11", tier="P1"),
    S("perf", "profile", "perf version 6.8.12", "6.8.12", tier="P1"),
    S("conan", "pkgmgr", "Conan version 2.9.2", "2.9.2", tier="P1"),
)

RUST_GO = (
    # rustup is never run (it can self-update); toolchains are found as folders, each its own install
    T("rustc", "compiler", tier="P1", tags=("rust",), sample="rustc 1.82.0 (f6e511eec 2024-10-15)", sample_version="1.82.0",
      version=("--version",), win=(f"{HOME}/.rustup/toolchains/*/bin/rustc.exe", f"{HOME}/.cargo/bin/rustc.exe"),
      lin=(f"{HOME}/.rustup/toolchains/*/bin/rustc", f"{HOME}/.cargo/bin/rustc"),
      mac=(f"{HOME}/.rustup/toolchains/*/bin/rustc", f"{HOME}/.cargo/bin/rustc"),
      path_regex=r"toolchains/(\d+\.\d+\.\d+)"),
    S("cargo", "pkgmgr", "cargo 1.82.0 (8f40fc59f 2024-08-21)", "1.82.0", tier="P1", tags=("rust", "build"),
      win=(f"{HOME}/.cargo/bin/cargo.exe",), lin=(f"{HOME}/.cargo/bin/cargo",), mac=(f"{HOME}/.cargo/bin/cargo",)),
    T("rustup", "vermgr", tier="P1", version=None, win=(f"{HOME}/.cargo/bin/rustup.exe",), lin=(f"{HOME}/.cargo/bin/rustup",),
      mac=(f"{HOME}/.cargo/bin/rustup",)),
    S("rust-analyzer", "lsp", "rust-analyzer 1.82.0 (f6e511e 2024-10-15)", "1.82.0", tier="P1", tags=("rust",)),
    S("go", "compiler", "go version go1.23.2 windows/amd64", "1.23.2", tier="P1", tags=("go",),
      win=(f"{PF}/Go/bin/go.exe",), lin=("/usr/local/go/bin/go", "/usr/bin/go"), mac=("/usr/local/go/bin/go", "/opt/homebrew/bin/go")),
    S("gopls", "lsp", "golang.org/x/tools/gopls v0.16.2", "0.16.2", tier="P1", tags=("go",),
      win=(f"{HOME}/go/bin/gopls.exe",), lin=(f"{HOME}/go/bin/gopls",), mac=(f"{HOME}/go/bin/gopls",)),
    S("dlv", "debug", "Delve Debugger\nVersion: 1.23.1\nBuild: $Id: abc", "1.23.1", ("version",), tier="P1", tags=("go",),
      win=(f"{HOME}/go/bin/dlv.exe",), lin=(f"{HOME}/go/bin/dlv",)),
)

JVM_LANGS = (
    S("kotlinc", "compiler", "info: kotlinc-jvm 2.0.21 (JRE 21.0.5+11-LTS)", "2.0.21", ("-version",), tier="P1", tags=("kotlin",),
      timeout=4.0, cost="c5"),
    S("scalac", "compiler", "Scala compiler version 3.5.2 -- Copyright 2002-2024, LAMP/EPFL", "3.5.2", ("-version",),
      tier="P1", tags=("scala",), timeout=4.0, cost="c5"),
    T("sbt", "build", tier="P1", version=None, tags=("scala", "jvm")),     # never run: starts a server
)

JS = (
    S("pnpm", "pkgmgr", "9.12.3", "9.12.3", tier="P1", tags=("js",), timeout=4.0, cost="c5"),
    S("yarn", "pkgmgr", "1.22.22", "1.22.22", tier="P1", tags=("js",), timeout=4.0, cost="c5"),
    S("deno", "runtime", "deno 2.0.6 (stable, release, x86_64-pc-windows-msvc)\nv8 13.0.245.12", "2.0.6", tier="P1", tags=("js",)),
    S("bun", "runtime", "1.1.34", "1.1.34", tier="P1", tags=("js",)),
    S("tsc", "compiler", "Version 5.6.3", "5.6.3", tier="P1", tags=("ts",), timeout=4.0, cost="c5"),
    S("eslint", "analysis", "v9.14.0", "9.14.0", tier="P1", tags=("js",), timeout=4.0, cost="c5"),
    S("prettier", "analysis", "3.3.3", "3.3.3", tier="P1", tags=("js", "format"), timeout=4.0, cost="c5"),
    S("typescript-language-server", "lsp", "4.3.3", "4.3.3", tier="P1", tags=("ts", "js"), timeout=4.0, cost="c5"),
)

DOTNET = (
    S("dotnet", "runtime", "9.0.100", "9.0.100", tier="P1", tags=("dotnet",), timeout=4.0, cost="c5",
      win=(f"{PF}/dotnet/dotnet.exe",), lin=("/usr/share/dotnet/dotnet", "/usr/lib/dotnet/dotnet", f"{HOME}/.dotnet/dotnet"),
      mac=("/usr/local/share/dotnet/dotnet",)),
    # SDKs are folders: one row per SDK, version from the folder name, nothing is run
    T("dotnet-sdk", "sdk", tier="P1", version=None, exe=("dotnet-sdk-none",), tags=("dotnet",), home_up=1,
      win=(f"{PF}/dotnet/sdk/*/dotnet.dll",), lin=("/usr/share/dotnet/sdk/*/dotnet.dll", "/usr/lib/dotnet/sdk/*/dotnet.dll",
                                                  f"{HOME}/.dotnet/sdk/*/dotnet.dll"),
      mac=("/usr/local/share/dotnet/sdk/*/dotnet.dll",), path_regex=r"/sdk/(\d+(?:\.\d+)+)"),
    S("netcoredbg", "debug", "NET Core Debugger 3.1.0-1031", "3.1.0", tier="P1", tags=("dotnet",)),
)

SCRIPTING = (
    S("php", "runtime", "PHP 8.3.13 (cli) (built: Oct 23 2024)", "8.3.13", tier="P1", tags=("php",)),
    S("composer", "pkgmgr", "Composer version 2.8.2 2024-10-29", "2.8.2", tier="P1", tags=("php",)),
    S("ruby", "runtime", "ruby 3.3.5p100 (2024-09-03 revision ab)", "3.3.5", tier="P1", tags=("ruby",)),
    S("gem", "pkgmgr", "3.5.22", "3.5.22", tier="P1", tags=("ruby",)),
    S("bundler", "pkgmgr", "Bundler version 2.5.22", "2.5.22", tier="P1", tags=("ruby",), exe=("bundle",)),
    S("perl", "runtime", "This is perl 5, version 40, subversion 0 (v5.40.0) built for x86_64-linux", "5.40.0", tier="P1",
      tags=("perl",), regex=r"\(v(\d+\.\d+\.\d+)\)", win=(f"{PF}/Git/usr/bin/perl.exe",)),
    S("lua", "runtime", "Lua 5.4.7  Copyright (C) 1994-2024 Lua.org, PUC-Rio", "5.4.7", ("-v",), tier="P1", tags=("lua",)),
)

OTHER_LANGS = (
    S("swift", "compiler", "Swift version 6.0.2 (swift-6.0.2-RELEASE)", "6.0.2", tier="P1", tags=("swift",)),
    S("dart", "runtime", "Dart SDK version: 3.5.4 (stable) (Wed Oct 16 2024)", "3.5.4", tier="P1", tags=("dart",)),
    T("flutter", "sdk", tier="P1", version=None, tags=("dart",), home_up=2,      # `flutter --version` may use git and the net
      win=(f"{HOME}/tools/flutter*/bin/flutter.bat", f"{HOME}/flutter/bin/flutter.bat"),
      lin=(f"{HOME}/tools/flutter*/bin/flutter", f"{HOME}/flutter/bin/flutter", f"{HOME}/snap/flutter/common/flutter/bin/flutter"),
      mac=(f"{HOME}/flutter/bin/flutter", "/opt/homebrew/bin/flutter")),
    S("ghc", "compiler", "The Glorious Glasgow Haskell Compilation System, version 9.4.8", "9.4.8", tier="P1",
      tags=("haskell",)),
    S("cabal", "pkgmgr", "cabal-install version 3.10.2.1\ncompiled using version 3.10.2.0", "3.10.2.1", tier="P1",
      tags=("haskell",)),
    S("stack", "build", "Version 2.15.5, Git revision abcdef (dirty) x86_64 hpack-0.37.0", "2.15.5", tier="P1",
      tags=("haskell",)),
    S("elixir", "runtime", "Erlang/OTP 27 [erts-15.1]\n\nElixir 1.17.3 (compiled with Erlang/OTP 27)", "1.17.3", tier="P1",
      tags=("beam",), regex=r"Elixir (\d+\.\d+\.\d+)"),
    T("erl", "runtime", tier="P1", version=None, tags=("beam",), path_regex=r"erts-(\d+(?:\.\d+)*)"),
    S("R", "runtime", "R version 4.4.2 (2024-10-31) -- \"Pile of Leaves\"", "4.4.2", tier="P1", tags=("r",),
      win=(f"{PF}/R/R-*/bin/R.exe",), lin=("/usr/bin/R",), mac=("/usr/local/bin/R",)),
    S("julia", "runtime", "julia version 1.11.1", "1.11.1", tier="P1", tags=("julia",)),
    S("zig", "compiler", "0.13.0", "0.13.0", ("version",), tier="P1", tags=("zig",)),
    S("nim", "compiler", "Nim Compiler Version 2.2.0 [Windows: amd64]", "2.2.0", tier="P1", tags=("nim",)),
)

VCS_EDITORS = (
    S("hg", "vcs", "Mercurial Distributed SCM (version 6.8.1)", "6.8.1", tier="P1", tags=("hg",)),
    S("svn", "vcs", "svn, version 1.14.3 (r1914730)", "1.14.3", tier="P1", tags=("svn",)),
    S("git-lfs", "vcs", "git-lfs/3.5.1 (GitHub; windows amd64; go 1.21.4)", "3.5.1", tier="P1", tags=("git",)),
    S("gh", "vcs", "gh version 2.62.0 (2024-11-06)", "2.62.0", tier="P1", tags=("hosting-cli",)),
    S("vim", "ide", "VIM - Vi IMproved 9.1 (2024 Jan 02, compiled Nov 1 2024)", "9.1", tier="P1", tags=("editor", "terminal")),
    S("nvim", "ide", "NVIM v0.10.2\nBuild type: Release", "0.10.2", tier="P1", tags=("editor", "terminal")),
    S("emacs", "ide", "GNU Emacs 29.4", "29.4", tier="P1", tags=("editor", "cli-safe")),
)

TOOLS_P1 = (
    S("kubectl", "cloud", "Client Version: v1.31.2\nKustomize Version: v5.4.2", "1.31.2", ("version", "--client"), tier="P1"),
    S("helm", "cloud", "v3.16.2+g13654a5", "3.16.2", ("version", "--short"), tier="P1"),
    S("terraform", "cloud", "Terraform v1.9.8\non windows_amd64", "1.9.8", ("version",), tier="P1"),
    S("shellcheck", "analysis", "ShellCheck - shell script analysis tool\nversion: 0.10.0", "0.10.0", tier="P1"),
    S("dot", "docs", "dot - graphviz version 12.2.0 (20241103.1931)", "12.2.0", ("-V",), tier="P1", tags=("graphviz",)),
    S("pandoc", "docs", "pandoc 3.5\nFeatures: +server", "3.5", tier="P1"),
    S("doxygen", "docs", "1.12.0 (abc)", "1.12.0", tier="P1"),
    S("sphinx-build", "docs", "sphinx-build 8.1.3", "8.1.3", tier="P1", tags=("python",)),
    S("mkdocs", "docs", "mkdocs, version 1.6.1 from /x (Python 3.12)", "1.6.1", tier="P1", tags=("python",)),
    S("mysql", "db", "mysql  Ver 8.0.40 for Linux on x86_64", "8.0.40", tier="P1", tags=("client",)),
    S("mariadb", "db", "mariadb  from 11.4.4-MariaDB, client 15.2 for Linux", "11.4.4", tier="P1", tags=("client",)),
    S("redis-cli", "db", "redis-cli 7.4.1", "7.4.1", tier="P1", tags=("client",)),
    S("mongosh", "db", "2.3.3", "2.3.3", tier="P1", tags=("client",), timeout=4.0, cost="c5"),
    S("sqlplus", "db", "SQL*Plus: Release 19.0.0.0.0 - Production", "19.0.0.0.0", ("-V",), tier="P1", tags=("client", "oracle")),
    S("tmux", "shell", "tmux 3.5a", "3.5", ("-V",), tier="P1", tags=("multiplexer",)),
    S("fnm", "vermgr", "fnm 1.37.1", "1.37.1", tier="P1", tags=("js",)),
    S("volta", "vermgr", "1.1.1", "1.1.1", tier="P1", tags=("js",)),
    S("mise", "vermgr", "2024.11.3 linux-x64 (2024-11-12)", "2024.11.3", tier="P1"),
    S("asdf", "vermgr", "v0.14.1-ccc", "0.14.1", tier="P1"),
)

P1 = (C_FAMILY + RUST_GO + JVM_LANGS + JS + DOTNET + SCRIPTING + OTHER_LANGS + VCS_EDITORS + TOOLS_P1)
