# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""P0 rows, part 2 (M1b): build tools, Python helpers, language servers, IDEs, version managers,
shells, containers, databases and Maven-repository jars. Layouts and samples are from memory
(taxonomy 4.2) unless ``live`` says otherwise."""

from __future__ import annotations

from .spec import InfoRule, RegRule, ToolSpec as T

PF, PF86, LAD, HOME = "{ProgramFiles}", "{ProgramFiles(x86)}", "{LOCALAPPDATA}", "{HOME}"


def S(name, category, sample, version, args=("--version",), tier="P0", **kw) -> T:
    """A simple row: found on PATH, version from one command."""
    return T(name, category, tier=tier, version=args, sample=sample, sample_version=version, **kw)


def m2_jar(name, category, folder, tags=()) -> T:
    """A jar in the local Maven repository: presence and version from the folder name only."""
    pattern = f"{HOME}/.m2/repository/{folder}/*/*.jar"
    return T(name, category, tags=tags, version=None, exe=(f"{name}-none",), win=(pattern,), lin=(pattern,),
             mac=(pattern,), skip=(r"-(sources|javadoc|tests|test-sources)\.jar$",), path_regex=r"/(\d+(?:\.\d+)+)[^/]*/[^/]+$")


BUILD = (
    T("maven", "build", tags=("jvm",), exe=("mvn",), version=None, tools_dirs=("apache-maven*", "maven*"), env_homes=(("MAVEN_HOME", "bin/mvn"), ("M2_HOME", "bin/mvn")),
      win=(f"{HOME}/tools/apache-maven-*/bin/mvn.cmd", f"{PF}/apache-maven-*/bin/mvn.cmd"),
      lin=("/usr/share/maven/bin/mvn", "/opt/maven/bin/mvn", f"{HOME}/.sdkman/candidates/maven/*/bin/mvn",
           f"{HOME}/tools/apache-maven-*/bin/mvn"),
      mac=("/opt/homebrew/Cellar/maven/*/libexec/bin/mvn", f"{HOME}/tools/apache-maven-*/bin/mvn"),
      info=(InfoRule("lib/maven-core-*.jar", r"maven-core-(\d+(?:\.\d+)+)\.jar", mode="name"),),
      path_regex=r"(?:apache-maven-|maven/|maven/\w+/)(\d+(?:\.\d+)+)"),   # never `mvn -v`: it starts a JVM
    T("gradle", "build", tags=("jvm",), version=None, tools_dirs=("gradle*",), env_homes=(("GRADLE_HOME", "bin/gradle"),),
      win=(f"{HOME}/tools/gradle-*/bin/gradle.bat", f"{HOME}/.sdkman/candidates/gradle/*/bin/gradle.bat"),
      lin=(f"{HOME}/.sdkman/candidates/gradle/*/bin/gradle", f"{HOME}/tools/gradle-*/bin/gradle", "/opt/gradle/*/bin/gradle"),
      mac=("/opt/homebrew/Cellar/gradle/*/libexec/bin/gradle", f"{HOME}/.sdkman/candidates/gradle/*/bin/gradle"),
      info=(InfoRule("lib/gradle-launcher-*.jar", r"gradle-launcher-(\d+(?:\.\d+)+)\.jar", mode="name"),),
      path_regex=r"gradle-(\d+(?:\.\d+)+)"),   # never `gradle --version`: it starts a daemon
    S("ant", "build", "Apache Ant(TM) version 1.10.14 compiled on August 16 2023", "1.10.14", ("-version",),
      tools_dirs=("apache-ant*",),
      timeout=4.0, cost="c5", tags=("jvm",), env_homes=(("ANT_HOME", "bin/ant"),),
      win=(f"{HOME}/tools/apache-ant-*/bin/ant.bat",), lin=(f"{HOME}/tools/apache-ant-*/bin/ant", "/usr/share/ant/bin/ant")),
    S("make", "build", "GNU Make 4.4.1", "4.4.1", lin=("/usr/bin/make",), mac=("/usr/bin/make",),
      win=(f"{HOME}/tools/make*/bin/make.exe",)),
)

PYTHON_HELPERS = (
    S("pip", "pkgmgr", "pip 24.0 from /usr/lib/python3/dist-packages/pip (python 3.12)", "24.0", tags=("python",)),
    S("uv", "pkgmgr", "uv 0.5.4 (a1b2c3d 2024-11-27)", "0.5.4", tags=("python",),
      win=(f"{HOME}/.local/bin/uv.exe", f"{HOME}/.cargo/bin/uv.exe"), lin=(f"{HOME}/.local/bin/uv", f"{HOME}/.cargo/bin/uv"),
      mac=(f"{HOME}/.local/bin/uv", "/opt/homebrew/bin/uv")),
    S("pipx", "pkgmgr", "1.7.1", "1.7.1", tags=("python",)),
    S("pytest", "test", "pytest 8.3.3", "8.3.3", tags=("python",)),
    S("coverage", "coverage", "Coverage.py, version 7.6.4 with C extension", "7.6.4", tags=("python",)),
    S("mypy", "analysis", "mypy 1.13.0 (compiled: yes)", "1.13.0", tags=("python", "types")),
    S("black", "analysis", "black, 24.10.0 (compiled: yes)", "24.10.0", tags=("python", "format")),
    S("ruff", "analysis", "ruff 0.8.1", "0.8.1", tags=("python", "lint", "lsp-capable")),
    S("pyright", "lsp", "pyright 1.1.389", "1.1.389", tags=("python",), timeout=4.0, cost="c5"),
    S("basedpyright", "lsp", "basedpyright 1.22.0\nbased on pyright 1.1.389", "1.22.0", tags=("python",), timeout=4.0,
      cost="c5"),
    S("pylsp", "lsp", "pylsp v1.12.0", "1.12.0", tags=("python",)),
    S("py-spy", "profile", "py-spy 0.3.14", "0.3.14", tags=("python", "sampling")),
)

# JDT LS has no version flag and is started through a launcher script: presence only.
JAVA_TOOLS = (
    T("jdtls", "lsp", tags=("jvm",), version=None, win=(f"{HOME}/tools/jdtls*/bin/jdtls",),
      lin=(f"{HOME}/tools/jdtls*/bin/jdtls", f"{HOME}/.local/share/nvim/mason/bin/jdtls"),
      mac=(f"{HOME}/tools/jdtls*/bin/jdtls", f"{HOME}/.local/share/nvim/mason/bin/jdtls"), path_regex=r"jdtls[-_](\d+(?:\.\d+)+)"),
    T("jmc", "profile", tags=("jvm", "viewer"), version=None, win=(f"{HOME}/tools/jmc*/jmc.exe", f"{PF}/Java/*/bin/jmc.exe"),
      lin=(f"{HOME}/tools/jmc*/jmc",), mac=("/Applications/JDK Mission Control.app/Contents/MacOS/jmc",),
      path_regex=r"jmc[-_](\d+(?:\.\d+)+)"),
    T("visualvm", "profile", tags=("jvm", "viewer"), version=None, win=(f"{HOME}/tools/visualvm*/bin/visualvm.exe",),
      lin=(f"{HOME}/tools/visualvm*/bin/visualvm",), mac=("/Applications/VisualVM.app/Contents/MacOS/visualvm",),
      path_regex=r"visualvm[_-](\d+(?:\.\d+)*)"),
    m2_jar("junit-console", "test", "org/junit/platform/junit-platform-console-standalone", ("jvm",)),
    m2_jar("jacoco-agent", "coverage", "org/jacoco/org.jacoco.agent", ("jvm",)),
    m2_jar("checkstyle", "analysis", "com/puppycrawl/tools/checkstyle", ("jvm", "lint")),
    m2_jar("spotbugs", "analysis", "com/github/spotbugs/spotbugs", ("jvm", "lint")),
    m2_jar("pmd", "analysis", "net/sourceforge/pmd/pmd-core", ("jvm", "lint")),
    m2_jar("h2", "db", "com/h2database/h2", ("jvm", "embedded")),
)


def jetbrains(name, folder, exe, toolbox, app, tier="P0") -> T:
    """A JetBrains IDE: lookups only (an IDE binary is never run); version from product-info.json."""
    return T(
        name, "ide", tier=tier, tags=("jetbrains",), exe=(exe,), version=None, home_up=2,
        win=(f"{PF}/JetBrains/{folder}*/bin/{exe}64.exe", f"{LAD}/Programs/{folder}*/bin/{exe}64.exe",
             f"{LAD}/JetBrains/Toolbox/apps/{toolbox}/ch-*/*/bin/{exe}64.exe"),
        lin=(f"/opt/{folder.replace(' ', '-').lower()}*/bin/{exe}.sh", f"/opt/{exe}*/bin/{exe}.sh",
             f"{HOME}/.local/share/JetBrains/Toolbox/apps/{toolbox}/ch-*/*/bin/{exe}.sh"),
        mac=(f"/Applications/{app}*.app/Contents/MacOS/{exe}", f"{HOME}/Applications/{app}*.app/Contents/MacOS/{exe}"),
        info=(InfoRule("product-info.json|Resources/product-info.json", r'"version"\s*:\s*"([^"]+)"'),),
    )


IDES = (
    jetbrains("intellij-idea", "IntelliJ IDEA", "idea", "IDEA-U", "IntelliJ IDEA"),
    jetbrains("pycharm", "PyCharm", "pycharm", "PyCharm-P", "PyCharm"),
    T("vscode", "ide", tags=("editor",), exe=("code",), version=None, home_up=2,
      win=(f"{LAD}/Programs/Microsoft VS Code/bin/code.cmd", f"{PF}/Microsoft VS Code/bin/code.cmd"),
      lin=("/usr/share/code/bin/code", "/opt/visual-studio-code/bin/code"),
      mac=("/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code",),
      info=(InfoRule("resources/app/package.json|package.json", r'"version"\s*:\s*"([^"]+)"'),)),
    T("eclipse", "ide", version=None, home_up=1, tools_dirs=("eclipse*",),
      win=(f"{HOME}/eclipse/*/eclipse/eclipse.exe", f"{HOME}/tools/eclipse*/eclipse.exe", f"{PF}/eclipse/eclipse.exe"),
      lin=("/opt/eclipse/eclipse", f"{HOME}/eclipse/*/eclipse/eclipse", f"{HOME}/tools/eclipse*/eclipse"),
      mac=("/Applications/Eclipse*.app/Contents/MacOS/eclipse",),
      info=(InfoRule(".eclipseproduct|../Eclipse/.eclipseproduct", r"version=(\S+)"),)),
)

VERMGRS = (
    S("pyenv", "vermgr", "pyenv 2.4.17", "2.4.17", tags=("python",), win=(f"{HOME}/.pyenv/pyenv-win/bin/pyenv.bat",),
      lin=(f"{HOME}/.pyenv/bin/pyenv",), mac=(f"{HOME}/.pyenv/bin/pyenv", "/opt/homebrew/bin/pyenv")),
    T("sdkman", "vermgr", tags=("jvm",), exe=("sdkman-none",), version=None,
      win=(f"{HOME}/.sdkman/bin/sdkman-init.sh",), lin=(f"{HOME}/.sdkman/bin/sdkman-init.sh",),
      mac=(f"{HOME}/.sdkman/bin/sdkman-init.sh",), info=(InfoRule("var/version", r"(\d+(?:\.\d+)+)"),)),
    T("nvm", "vermgr", tags=("js",), exe=("nvm-none",), version=None, home_up=1,   # a sourced script: never run
      lin=(f"{HOME}/.nvm/nvm.sh",), mac=(f"{HOME}/.nvm/nvm.sh",),
      info=(InfoRule("package.json", r'"version"\s*:\s*"([^"]+)"'),)),
    T("nvm-windows", "vermgr", tags=("js",), exe=("nvm",), version=("version",), sample="1.1.12",
      sample_version="1.1.12", win=("{NVM_HOME}/nvm.exe", "{APPDATA}/nvm/nvm.exe"), home_up=1),
    T("scoop", "vermgr", version=None, win=(f"{HOME}/scoop/shims/scoop.cmd",)),     # slow, may update: presence only
    S("choco", "vermgr", "2.3.0", "2.3.0", win=("{ProgramData}/chocolatey/bin/choco.exe",)),
    T("winget", "vermgr", version=None, win=(f"{LAD}/Microsoft/WindowsApps/winget.exe",)),   # never run: source refresh
    T("brew", "vermgr", version=None, lin=("/home/linuxbrew/.linuxbrew/bin/brew",),
      mac=("/opt/homebrew/bin/brew", "/usr/local/bin/brew")),                                # never run: auto-update
)

SHELLS = (
    S("zsh", "shell", "zsh 5.9 (x86_64-apple-darwin23.0)", "5.9", lin=("/usr/bin/zsh", "/bin/zsh"), mac=("/bin/zsh",)),
    S("fish", "shell", "fish, version 3.7.1", "3.7.1", lin=("/usr/bin/fish",), mac=("/opt/homebrew/bin/fish",)),
    T("pwsh", "shell", version=None, win=(f"{PF}/PowerShell/*/pwsh.exe",), lin=("/usr/bin/pwsh", "/opt/microsoft/powershell/*/pwsh"),
      mac=("/usr/local/bin/pwsh", "/opt/homebrew/bin/pwsh"), path_regex=r"/(\d+(?:\.\d+)*)/"),
)

CONTAINERS = (
    S("podman", "container", "podman version 5.3.1", "5.3.1", tags=("engine-client",),
      win=(f"{PF}/RedHat/Podman/podman.exe",), lin=("/usr/bin/podman",), mac=("/opt/homebrew/bin/podman",)),
    T("wsl-distro", "container", version=None, exe=("wsl-none",), tags=("wsl", "listed-not-probed"),
      registry=(RegRule(r"Software\Microsoft\Windows\CurrentVersion\Lxss\*", "BasePath", None, "DistributionName"),)),
)

DATABASES = (
    S("psql", "db", "psql (PostgreSQL) 16.4", "16.4", tags=("client",),
      win=(f"{PF}/PostgreSQL/*/bin/psql.exe",), lin=("/usr/lib/postgresql/*/bin/psql",),
      mac=("/Library/PostgreSQL/*/bin/psql", "/opt/homebrew/opt/postgresql@*/bin/psql")),
)

MORE = BUILD + PYTHON_HELPERS + JAVA_TOOLS + IDES + VERMGRS + SHELLS + CONTAINERS + DATABASES
