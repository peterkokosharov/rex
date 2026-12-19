# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Sonar rows and the small P0 gap rows (taxonomy section 5). Presence and versions come from folder
and jar NAMES only: nothing here is ever run, and no token, ``sonar-project.properties`` or
``sonar-scanner.properties`` content is read."""

from __future__ import annotations

from .spec import InfoRule, ToolSpec as T

PF, APPDATA, HOME = "{ProgramFiles}", "{APPDATA}", "{HOME}"
_VER = r"(\d+(?:\.\d+)+)"

SONAR = (
    # The CLI scanner is a launcher for a JVM: `--version` would start one, so it is never run.
    T("sonar-scanner", "analysis", tags=("sonar", "cli"), version=None, tools_dirs=("sonar-scanner*",),
      env_homes=(("SONAR_SCANNER_HOME", "bin/sonar-scanner"),),
      win=(f"{PF}/sonar-scanner*/bin/sonar-scanner.bat", "{SystemDrive}/sonar-scanner*/bin/sonar-scanner.bat"),
      lin=("/opt/sonar-scanner*/bin/sonar-scanner", "/usr/local/sonar-scanner*/bin/sonar-scanner"),
      mac=("/opt/homebrew/bin/sonar-scanner", "/usr/local/bin/sonar-scanner"),
      info=(InfoRule("lib/sonar-scanner-cli-*.jar", rf"sonar-scanner-cli-{_VER}\.jar", mode="name"),),
      path_regex=rf"sonar-scanner-{_VER}"),
    # The server is a portable folder; it is never started. Version from lib/sonar-application-<ver>.jar.
    T("sonarqube", "analysis", tags=("sonar", "server"), version=None, exe=("sonarqube-none",), home_up=3,
      tools_dirs=("sonarqube*",), tools_rel=("bin/windows-x86-64/StartSonar.bat", "bin/linux-x86-64/sonar.sh",
                                              "bin/macosx-universal-64/sonar.sh"),
      win=(f"{HOME}/tools/sonarqube-*/bin/windows-x86-64/StartSonar.bat",
           f"{PF}/sonarqube*/bin/windows-x86-64/StartSonar.bat",
           "{SystemDrive}/sonarqube*/bin/windows-x86-64/StartSonar.bat"),
      lin=(f"{HOME}/tools/sonarqube-*/bin/linux-x86-64/sonar.sh", "/opt/sonarqube*/bin/linux-x86-64/sonar.sh"),
      mac=(f"{HOME}/tools/sonarqube-*/bin/macosx-universal-64/sonar.sh",
           "/opt/sonarqube*/bin/macosx-universal-64/sonar.sh"),
      info=(InfoRule("lib/sonar-application-*.jar", rf"sonar-application-{_VER}\.jar", mode="name"),),
      path_regex=rf"sonarqube-{_VER}"),
    # IDE plugin folders, names only (the folder name carries the version where the IDE puts one there).
    T("sonarlint-vscode", "analysis", tags=("sonar", "ide-plugin"), version=None, exe=("sonarlint-none",), home_up=1,
      win=(f"{HOME}/.vscode/extensions/sonarsource.sonarlint-vscode-*",),
      lin=(f"{HOME}/.vscode/extensions/sonarsource.sonarlint-vscode-*",),
      mac=(f"{HOME}/.vscode/extensions/sonarsource.sonarlint-vscode-*",),
      path_regex=rf"sonarlint-vscode-{_VER}"),
    T("sonarlint-jetbrains", "analysis", tags=("sonar", "ide-plugin"), version=None, exe=("sonarlint-none",),
      home_up=1,
      win=(f"{APPDATA}/JetBrains/*/plugins/sonarlint*", f"{APPDATA}/JetBrains/*/plugins/sonarqube*"),
      lin=(f"{HOME}/.local/share/JetBrains/*/sonarlint*", f"{HOME}/.local/share/JetBrains/*/sonarqube*"),
      mac=(f"{HOME}/Library/Application Support/JetBrains/*/plugins/sonarlint*",
           f"{HOME}/Library/Application Support/JetBrains/*/plugins/sonarqube*")),
)

#: Taxonomy P0 rows that were missing: DAP adapters (VS Code extension folders, names only), cmd,
#: and the local Maven repository itself (presence).
GAPS = (
    T("debugpy", "dap", tags=("python", "dap"), version=None, exe=("debugpy-none",), home_up=1,
      win=(f"{HOME}/.vscode/extensions/ms-python.debugpy-*",), lin=(f"{HOME}/.vscode/extensions/ms-python.debugpy-*",),
      mac=(f"{HOME}/.vscode/extensions/ms-python.debugpy-*",), path_regex=rf"debugpy-{_VER}"),
    T("java-debug", "dap", tags=("jvm", "dap"), version=None, exe=("java-debug-none",), home_up=1,
      win=(f"{HOME}/.vscode/extensions/vscjava.vscode-java-debug-*",),
      lin=(f"{HOME}/.vscode/extensions/vscjava.vscode-java-debug-*",
           f"{HOME}/.local/share/nvim/mason/packages/java-debug-adapter"),
      mac=(f"{HOME}/.vscode/extensions/vscjava.vscode-java-debug-*",
           f"{HOME}/.local/share/nvim/mason/packages/java-debug-adapter"),
      path_regex=rf"java-debug-{_VER}"),
    T("cmd", "shell", version=None, exe=("cmd",), win=("{SystemRoot}/System32/cmd.exe",)),
    T("m2-repository", "pkgmgr", tags=("jvm", "presence"), version=None, exe=("m2-none",), home_up=1,
      win=(f"{HOME}/.m2/repository",), lin=(f"{HOME}/.m2/repository",), mac=(f"{HOME}/.m2/repository",)),
)

SONAR_ROWS = SONAR + GAPS
