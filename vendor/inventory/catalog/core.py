# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""P0 core rows (M1a): the aifw default tools, Java, Python, Node, and the agent hosts.

Folder layouts, registry keys and sample outputs are from memory unless ``live`` names a system
where the row was run on a real machine. A wrong guess costs a missing install, never a crash.
"""

from __future__ import annotations

from .spec import InfoRule, RegRule, ToolSpec as T

PF = "{ProgramFiles}"
PF86 = "{ProgramFiles(x86)}"
LAD = "{LOCALAPPDATA}"

GIT = T(
    "git", "vcs", tags=("git",),
    win=(f"{PF}/Git/cmd/git.exe", f"{PF86}/Git/cmd/git.exe", f"{LAD}/Programs/Git/cmd/git.exe"),
    lin=("/usr/bin/git", "/usr/local/bin/git"), mac=("/opt/homebrew/bin/git", "/usr/local/bin/git"),
    registry=(RegRule(r"SOFTWARE\GitForWindows", "InstallPath", "cmd/git.exe"),),
    sample="git version 2.47.1.windows.1", sample_version="2.47.1", live=("windows",),
)

# Git Bash only: the WSL stub System32\bash.exe and the WindowsApps alias start WSL, not bash.
BASH = T(
    "bash", "shell", tags=("posix",),
    skip=(r"/system32/bash\.exe$", r"/windowsapps/bash\.exe$"),
    win=(f"{PF}/Git/bin/bash.exe", f"{PF86}/Git/bin/bash.exe", f"{LAD}/Programs/Git/bin/bash.exe"),
    lin=("/usr/bin/bash", "/bin/bash"), mac=("/opt/homebrew/bin/bash", "/usr/local/bin/bash"),
    registry=(RegRule(r"SOFTWARE\GitForWindows", "InstallPath", "bin/bash.exe"),),
    sample="GNU bash, version 5.2.37(1)-release (x86_64-pc-msys)", sample_version="5.2.37",
)

PYTHON = T(
    "python", "runtime", tags=("python",), exe=("python", "python3"),
    tools_dirs=("python*", "cpython*"),
    skip=(r"/windowsapps/",),     # Store alias: a 0-byte reparse point, never run
    win=(f"{LAD}/Programs/Python/Python*/python.exe", f"{PF}/Python*/python.exe",
         "{SystemDrive}/Python*/python.exe", "{HOME}/.pyenv/pyenv-win/versions/*/python.exe",
         "{APPDATA}/uv/python/*/python.exe"),
    lin=("/usr/bin/python3.[0-9]", "/usr/bin/python3.[0-9][0-9]", "/usr/local/bin/python3.[0-9][0-9]",
         "{HOME}/.pyenv/versions/*/bin/python", "{HOME}/.local/share/uv/python/*/bin/python3"),
    mac=("/Library/Frameworks/Python.framework/Versions/*/bin/python3", "/opt/homebrew/bin/python3.[0-9][0-9]",
         "{HOME}/.pyenv/versions/*/bin/python", "{HOME}/.local/share/uv/python/*/bin/python3"),
    registry=(RegRule(r"SOFTWARE\Python\PythonCore\*\InstallPath", "ExecutablePath"),),
    home_up=1, path_regex=r"/(?:versions|python|Python)[-/]?(?:cpython-)?(\d+\.\d+(?:\.\d+)?)",
    sample="Python 3.12.7", sample_version="3.12.7", live=("windows",),
)

NODE = T(
    "node", "runtime", tags=("js",),
    win=(f"{PF}/nodejs/node.exe", "{NVM_HOME}/v*/node.exe", "{APPDATA}/nvm/v*/node.exe"),
    lin=("/usr/bin/node", "/usr/local/bin/node", "{HOME}/.nvm/versions/node/*/bin/node"),
    mac=("/opt/homebrew/bin/node", "/usr/local/bin/node", "{HOME}/.nvm/versions/node/*/bin/node"),
    path_regex=r"/(?:v|node-)(\d+\.\d+\.\d+)/", timeout=4.0, sample="v22.11.0", sample_version="22.11.0",
)

NPM = T(
    "npm", "pkgmgr", tags=("js",), timeout=4.0, cost="c5", tools_dirs=("node*",),
    win=(f"{PF}/nodejs/npm.cmd",), lin=("/usr/bin/npm", "/usr/local/bin/npm"),
    mac=("/opt/homebrew/bin/npm", "/usr/local/bin/npm"),
    sample="10.9.0", sample_version="10.9.0",
)

JAVA_REG = (
    RegRule(r"SOFTWARE\JavaSoft\JDK\*", "JavaHome", "bin/java.exe"),
    RegRule(r"SOFTWARE\JavaSoft\JRE\*", "JavaHome", "bin/java.exe"),
    RegRule(r"SOFTWARE\JavaSoft\Java Development Kit\*", "JavaHome", "bin/java.exe"),
    RegRule(r"SOFTWARE\JavaSoft\Java Runtime Environment\*", "JavaHome", "bin/java.exe"),
    RegRule(r"SOFTWARE\Eclipse Adoptium\JDK\*\hotspot\MSI", "Path", "bin/java.exe"),
    RegRule(r"SOFTWARE\Eclipse Adoptium\JRE\*\hotspot\MSI", "Path", "bin/java.exe"),
    RegRule(r"SOFTWARE\Azul Systems\Zulu\*", "InstallationPath", "bin/java.exe"),
    RegRule(r"SOFTWARE\Microsoft\JDK\*\hotspot\MSI", "Path", "bin/java.exe"),
)
JAVA_USER = ("{HOME}/.jdks/*/bin/java", "{HOME}/.sdkman/candidates/java/*/bin/java", "{HOME}/tools/jdk*/bin/java")

JAVA = T(
    "java", "runtime", tags=("jvm",), version=("-version",), regex=r'version "([^"]+)"', stream="stderr",
    timeout=3.0, cost="c5", tools_dirs=("jdk*", "*jdk*", "jre*", "temurin*", "corretto*", "zulu*", "java*"),
    env_homes=(("JAVA_HOME", "bin/java"),),
    skip=(r"/oracle/java/javapath/", r"/common files/oracle/java/"),   # shims, resolved via registry
    registry=JAVA_REG,
    win=tuple(f"{base}/{vendor}/*/bin/java.exe"
              for base in (PF, PF86) for vendor in ("Java", "Eclipse Adoptium", "Zulu", "Microsoft",
                                                    "Amazon Corretto", "BellSoft", "Semeru"))
    + tuple(p + ".exe" for p in JAVA_USER),
    lin=("/usr/lib/jvm/*/bin/java", "/opt/*jdk*/bin/java", "/opt/java/*/bin/java") + JAVA_USER,
    mac=("/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java",
         "{HOME}/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java") + JAVA_USER,
    info=(InfoRule("release", r'JAVA_VERSION="([^"]+)"'),
          InfoRule("release", r'IMPLEMENTOR="([^"]+)"', field="vendor")),
    kinds=(("javac", "jdk"),), default_kind="jre", siblings=("jdb", "jcmd", "jfr", "jlink", "jpackage", "jshell"),
    sample='openjdk version "21.0.5" 2024-10-15 LTS\nOpenJDK Runtime Environment Temurin-21.0.5+11',
    sample_version="21.0.5",
)

DOCKER = T(
    "docker", "container", tags=("engine-client",),
    win=(f"{PF}/Docker/Docker/resources/bin/docker.exe",), lin=("/usr/bin/docker", "/usr/local/bin/docker"),
    mac=("/Applications/Docker.app/Contents/Resources/bin/docker", "/usr/local/bin/docker"),
    sample="Docker version 27.3.1, build ce12230", sample_version="27.3.1",
)

DOCKER_COMPOSE = T(
    "docker-compose", "container", tags=("compose",), exe=("docker-compose",),
    win=(f"{PF}/Docker/Docker/resources/bin/docker-compose.exe",),
    lin=("/usr/bin/docker-compose", "/usr/local/bin/docker-compose"), mac=("/usr/local/bin/docker-compose",),
    sample="Docker Compose version v2.29.7", sample_version="2.29.7",
)

SQLITE3 = T(
    "sqlite3", "db", tags=("embedded", "cli"),
    win=("{HOME}/tools/sqlite*/sqlite3.exe",), lin=("/usr/bin/sqlite3",), mac=("/usr/bin/sqlite3",),
    sample="3.46.1 2024-08-13 09:16:08 c9c2ab54ba1f5f46360f1b4f35d849cd3f4c4fc5 (64-bit)",
    sample_version="3.46.1",
)

# Agent hosts (inventory design 3.2). ``rex --version`` is a guess.
AGENTS = tuple(
    T(name, "agent", tags=("host",), win=(f"{{HOME}}/.local/bin/{name}.exe",) if name == "claude" else (),
      lin=(f"{{HOME}}/.local/bin/{name}",), mac=(f"{{HOME}}/.local/bin/{name}",),
      timeout=4.0, cost="c5", sample=sample, sample_version=version)
    for name, sample, version in (
        ("claude", "2.0.5 (Claude Code)", "2.0.5"), ("goose", "1.0.20", "1.0.20"),
        ("rex", "rex 0.4.0", "0.4.0"), ("opencode", "0.15.3", "0.15.3"), ("aider", "aider 0.60.1", "0.60.1"),
    )
)

CORE = (GIT, BASH, PYTHON, NODE, NPM, JAVA, DOCKER, DOCKER_COMPOSE, SQLITE3) + AGENTS
