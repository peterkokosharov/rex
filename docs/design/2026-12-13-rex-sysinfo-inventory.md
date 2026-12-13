# rex sysinfo as an inventory view: design

Date: 2026-12-13. Author: claude-opus-5-5 (design only, no code). Worktree read: `C:\private\rex-wt-cli`, branch
`rex-cli`, read-only. **V** = checked in a file named in Sources; **A** = assumed, to be checked in the step that
needs it; **M** = from memory (not checked on a machine).

## 0. Decision: inventory vs sysinfo

`inventory` (owner's MIT package, design 2026-12-11) is designed but not built. rex needs the view now.
**Decision: rex sysinfo is a thin, read-only VIEW. Its probes are written to inventory's probe contract and
vocabulary, so they move into inventory unchanged; rex keeps only the rex-specific probes (rex state, kiko mode and
kiko models) as inventory `extra_probes`.** Reasons:
- one model, no rival: section data maps 1:1 to inventory tables (table in 0.1); no db, no `--save` in rex (a view
  never writes; storing is inventory's job);
- same probe contract as inventory 3.x: every probe returns `None` or a dict, never raises, has a timeout, takes
  injected `which`, `runner`, `http_get`, `clock`, plus here `fs` and `registry` (section 6);
- when inventory v1.0 ships, rex vendors it (hash-pinned, unmodified, as inventory 4.4 says) and the generic probes
  (machine, tools) are replaced by `inventory.snapshot(tool_names=..., extra_probes={...})`. The JSON shape below
  does not change for rex users at that switch.
- inventory stays tokenless (its gateway probe sends no auth header, inventory 3.3). The one probe that uses kiko's
  management token (section 4) is a rex `extra_probe`, never part of inventory's generic gateway probe.

Clean room: rex is MIT. The writer gets THIS file, the rex worktree and kiko's `docs/API-CONTRACT.md`; nothing
else. Ideas from the owner's other tools are restated here as requirements only.

### 0.1 Sections and their inventory tables
| section | msinfo32 analogue (M) | inventory table |
|---|---|---|
| `summary` | System Summary (OS, version, build, model, processor, RAM, time zone) | machines |
| `hardware` | Components (processor, storage, display) - only CPU, RAM, disks here | machines |
| `where` | (none; today's `rex sysinfo` rows: OS, host app, container, channel) | machines (extra) |
| `java`, `ide`, `python`, `shell`, `node`, `build`, `containers`, `databases` | Software Environment (drivers, services, env vars, startup programs) - only developer tools here | tools (+ CR-1) |
| `rex` | (none) | hosts (row `rex`, `model_source = kiko`) |
| `backend` | (none) | gateways, endpoints, models, model_use (`class_source = kiko`) |
Not taken from msinfo32: Hardware Resources (IRQ, DMA, I/O, memory ranges), drivers, print jobs, running tasks,
loaded modules, network connections, OLE registration, error reports. Too slow, too private, no use to a coder.

CR-1 (change request to the inventory design, decided technically): `tools` must allow several installs of one
tool (three JDKs): unique key `(name, machine_id, path)` instead of `(name, machine_id)`, plus optional columns
`vendor`, `kind` (`jdk`/`jre`/`ide`/...), `source` (`path`/`registry`/`dir`/`env`). To be added in inventory m5
before it is released; until then rex's JSON already carries these fields.

## 1. Command line

`rex sysinfo [--json] [--section NAME[,NAME...]] [--fresh]`
- no option: every section as plain text, in the order of 0.1 (`where` first, as today).
- `--section`: only those sections; an unknown name is a usage error that lists the valid names (exit 2).
- `--json`: one object (section 5), same sections.
- `--fresh`: ignore the cache (2.2).
- Exit: 0 when the report was produced (warnings go into `findings`, a view is not a check: `rex doctor` is the
  check); 2 = usage (rex's own convention, kept; inventory's 4 maps to rex's 2). Any probe failure is a finding,
  never an exit code.
- `rex doctor` keeps "does it work" (modes, backend reachable); sysinfo is "what is here". Both use the same
  backend-mode helper (4.1), so they never disagree.
- The TUI Sysinfo dialog shows `where`, `summary` and the one backend mode line only (no subprocess, under 0.5 s).

## 2. Cost

### 2.1 Budget (total under 3 s on a warm machine, A until measured in step S10)
- All probes run in one `ThreadPoolExecutor(max_workers=8)`. A global deadline of 2.5 s: a probe not done by then
  is shown as `timeout` (finding `probe-timeout`), its thread is left to finish and its result is dropped.
- Subprocess per call: timeout 2 s, `stdin=DEVNULL`, no shell, `capture_output`, env unchanged, on Windows
  `creationflags=CREATE_NO_WINDOW` (no console flash, no focus taken). Output cut at 64 KB.
- File reads (release files, `product-info.json`, registry) before subprocesses: they cost milliseconds.
  A version is taken from a file whenever one exists; a subprocess runs only when no file tells it.
- HTTP: loopback only, connect 0.3 s, read 1.0 s, no proxy (`ProxyHandler({})`), redirects NOT followed.
- Directory scans are one level deep in named folders only; never a recursive disk walk.

### 2.2 Cache
- Only slow, stable facts: tool versions found by subprocess, keyed by `(resolved path, size, mtime)`. TTL 24 h.
- Never cached: backend, kiko, open ports, WSL state, env-derived facts.
- File: `<user cache dir>/rex/sysinfo-cache.json` (Windows `%LOCALAPPDATA%`, Linux `$XDG_CACHE_HOME` or
  `~/.cache`, macOS `~/Library/Caches`). It holds the already redacted values only, so it carries nothing that the
  printed output would not. A broken or foreign-version cache file is ignored and rewritten.

## 3. Probes per section

Notation: `which(x)` = `shutil.which`; `run(...)` = the injected runner; `reg(...)` = `winreg` read of HKLM, then
HKCU, both 64- and 32-bit views (`KEY_WOW64_64KEY` / `KEY_WOW64_32KEY`); `~` = the home folder. Version = first
`\d+(\.\d+)+` of the text unless said otherwise.

### 3.1 summary and hardware
| field | Windows | Linux | macOS |
|---|---|---|---|
| os name, version, build | reg `SOFTWARE\Microsoft\Windows NT\CurrentVersion`: `ProductName`, `DisplayVersion`, `CurrentBuild`, `UBR`; build >= 22000 = "Windows 11" (ProductName still says 10) | `/etc/os-release` `PRETTY_NAME`, `VERSION_ID` | `platform.mac_ver()` |
| kernel, arch | `platform.release()`, `platform.machine()` | same | same |
| machine maker, model | reg `HARDWARE\DESCRIPTION\System\BIOS`: `SystemManufacturer`, `SystemProductName` | `/sys/class/dmi/id/sys_vendor`, `product_name` | `run(sysctl -n hw.model)` |
| CPU | reg `HARDWARE\DESCRIPTION\System\CentralProcessor\0`: `ProcessorNameString` | `/proc/cpuinfo` `model name` | `run(sysctl -n machdep.cpu.brand_string)` |
| cores | `os.cpu_count()` | same | same |
| RAM total | `ctypes` `GlobalMemoryStatusEx` | `/proc/meminfo` `MemTotal` | `run(sysctl -n hw.memsize)` |
| disks | `shutil.disk_usage` of the home drive and the rex install folder (total, free, GB) | same | same |
| time zone, locale | `time.tzname`, `locale.getlocale()` | same | same |
| WSL / container | existing `rexlib.container` rows, unchanged (section `where`) | same | same |
Never: serial numbers, BIOS version strings with serials, MAC or IP addresses, host name, user name.

### 3.2 java (all JDKs and JREs)
Candidates, deduplicated by resolved real path; each gets the flags `JAVA_HOME` and `on PATH` where true.
| source | Windows | Linux | macOS |
|---|---|---|---|
| env | `JAVA_HOME` (path, redacted) | same | same |
| PATH | `which(java)` -> home = parent of `bin` (resolve symlinks; skip `C:\ProgramData\Oracle\Java\javapath` and `Common Files\Oracle\Java` shims by resolving their target via the registry entry instead) | `which(java)` resolved (`/etc/alternatives` chain) | `which(java)`; `/usr/bin/java` is a stub: resolve via `run(/usr/libexec/java_home)` |
| registry | `SOFTWARE\JavaSoft\{JDK,JRE,Java Development Kit,Java Runtime Environment}\<ver>`: `JavaHome`; `SOFTWARE\Eclipse Adoptium\{JDK,JRE}\<ver>\hotspot\MSI`: `Path`; `SOFTWARE\Azul Systems\Zulu\*`: `InstallationPath`; `SOFTWARE\Microsoft\JDK\*` (A: verify key names on a machine) | - | - |
| well-known dirs (one level) | `C:\Program Files\{Java,Eclipse Adoptium,Zulu,Microsoft,Amazon Corretto,BellSoft}\*`, same under `Program Files (x86)` | `/usr/lib/jvm/*`, `/opt/*jdk*`, `/opt/java/*` | `/Library/Java/JavaVirtualMachines/*/Contents/Home`, `~/Library/Java/JavaVirtualMachines/*/Contents/Home` |
| per-user | `~/.jdks/*` (IDE downloads), `~/.sdkman/candidates/java/*`, `~/tools/jdk*` (portable unpacked JDKs) | same | same |
Per candidate (a folder with `bin/java[.exe]`):
- version, vendor: the JDK's `release` file (`JAVA_VERSION`, `JAVA_RUNTIME_VERSION`, `IMPLEMENTOR`), no subprocess.
- no `release` file (old JREs): `run([java, -version])`, read stderr, version from the first quoted string.
- kind: `jdk` if `bin/javac[.exe]` exists, else `jre`. arch from `release` `OS_ARCH` when present.
- finding `java-home-missing` when `JAVA_HOME` points to a folder without `bin/java`; finding
  `java-home-differs` when PATH java and JAVA_HOME are different installs (common cause of build surprises).

### 3.3 ide (JetBrains first, then VS Code and Eclipse)
Every JetBrains IDE folder holds `product-info.json` (`name`, `version`, `buildNumber`, `productCode`): read it, no
subprocess (V for current IDEs is A: confirm the field names on one install).
| source | Windows | Linux | macOS |
|---|---|---|---|
| registry | `SOFTWARE\JetBrains\<Product>\<build>` (default value = install folder); `SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*` where `Publisher` = JetBrains: `DisplayName`, `DisplayVersion`, `InstallLocation` | - | - |
| Toolbox | `%LOCALAPPDATA%\JetBrains\Toolbox\apps\*\ch-*\*` (old layout) and `%LOCALAPPDATA%\Programs\*` (Toolbox 2.x) | `~/.local/share/JetBrains/Toolbox/apps/*` | `~/Applications/*.app` |
| system dirs | `C:\Program Files\JetBrains\*` | `/opt/*idea*`, `/opt/*pycharm*`, `/snap/*/current` (names starting with `intellij-idea`, `pycharm`) | `/Applications/*.app/Contents/Resources/product-info.json` |
| bundled JBR | `<ide>/jbr/release` -> shown as the IDE's runtime, NOT listed under `java` (it is not for builds) | same | same |
Also: VS Code `<install>/resources/app/package.json` `version` (Windows `%LOCALAPPDATA%\Programs\Microsoft VS
Code`, `C:\Program Files\Microsoft VS Code`; Linux `/usr/share/code`; macOS `/Applications/Visual Studio
Code.app/Contents/Resources/app`); Eclipse `<install>/.eclipseproduct` `version`. Never run an IDE binary.

### 3.4 python
- rex's own: `sys.executable`, `platform.python_version()`, venv yes/no (`sys.prefix != sys.base_prefix`).
- installs: Windows reg `SOFTWARE\Python\PythonCore\<ver>\InstallPath` (HKCU and HKLM) and
  `SOFTWARE\Python\<Company>\<tag>` (PEP 514: `Version`, `SysArchitecture`); Linux `/usr/bin/python3.*`,
  `/usr/local/bin/python3.*`; macOS `/Library/Frameworks/Python.framework/Versions/*`, `/opt/homebrew/bin/python3.*`,
  `/usr/local/bin/python3.*`; all: `~/.pyenv/versions/*`, `~/.local/share/uv/python/*` (uv folder names carry the
  version). Version from the registry or the folder name; PATH entries (`python`, `python3`, `py`) get
  `run([x, --version])`. Skip the Windows Store stub `WindowsApps\python.exe` (size 0 reparse point: shown as
  `store alias (not a Python)`).
- venvs (never a disk scan): active `VIRTUAL_ENV`; `<cwd>/.venv`, `<cwd>/venv`; rex's own. Each: `pyvenv.cfg`
  `version` / `version_info` and `home` (redacted).
- rex's libraries: `importlib.metadata.version` of `kikolib`, `rexlib`, `py-vision-free` (installed or not).

### 3.5 shell, vcs, node, build
| tool | detection | version |
|---|---|---|
| git | `which(git)`; Windows also reg `SOFTWARE\GitForWindows`: `InstallPath` | `git --version` |
| Git Bash (Windows) | `<GitForWindows>\bin\bash.exe`; skip `System32\bash.exe` (WSL stub) | `bash --version` first line |
| bash, zsh, fish, pwsh | `which` | `--version` (pwsh: presence and path only, not run) |
| shell in use | `SHELL` (Linux/macOS), `ComSpec` name only (Windows), rex's `[tools] shell` from `--show-config` | - |
| node, npm | `which`; nvm folders `NVM_HOME\v*` (Windows), `~/.nvm/versions/node/*` | node `--version`; nvm ones from folder names |
| Maven | `which(mvn)`, `MAVEN_HOME`/`M2_HOME`, `~/tools/apache-maven-*`, `/usr/share/maven`, `/opt/homebrew/Cellar/maven/*` | from `<home>/lib/maven-core-<ver>.jar` name (no JVM start); wrappers in use: `~/.m2/wrapper/dists/*` names |
| Gradle | `which(gradle)`, `GRADLE_HOME`, `~/.sdkman/candidates/gradle/*` | from `<home>/lib/gradle-launcher-<ver>.jar` name; wrapper dists `~/.gradle/wrapper/dists/*` names |
| ant, make, cmake | `which` | `--version` |
Never `mvn -v` or `gradle --version` (JVM start, daemon start: seconds).

### 3.6 containers
- docker, podman: `which` + `--version`. Podman machine: `run([podman, machine, list, --format, json])` only when
  podman exists (fields `Name`, `Running`, `VMType`); docker context or daemon: NOT probed (may start Docker Desktop).
- WSL (Windows): distro list from reg `HKCU\Software\Microsoft\Windows\CurrentVersion\Lxss\{guid}`:
  `DistributionName`, `Version` (1/2), default from `Lxss` `DefaultDistribution`. No subprocess for the list.
  Running state: `run([wsl.exe, --list, --running, --quiet])`; output is UTF-16-LE: decode as such, strip NULs.
  `wsl -l -v` is not used (slower, same data). If `wsl.exe` hangs, the 2 s timeout marks state `unknown`.
- Linux/macOS: `which(lxc)`, `which(kubectl)` presence only.

### 3.7 databases
| db | client | server / install | running? |
|---|---|---|---|
| PostgreSQL | `psql --version` | Windows reg `SOFTWARE\PostgreSQL\Installations\*`: `Version`, `Base Directory`; Linux `/usr/lib/postgresql/*` names; macOS `/Library/PostgreSQL/*`, Homebrew `postgresql@*` | TCP connect 127.0.0.1:5432 |
| MySQL / MariaDB | `mysql --version`, `mariadb --version` | Windows reg `SOFTWARE\MySQL AB\*`, `SOFTWARE\MariaDB*`; Linux `/usr/sbin/mysqld` | 3306 |
| SQLite | `sqlite3 --version`; library: `sqlite3.sqlite_version` (always) | - | - |
| H2 | - | jar versions under `~/.m2/repository/com/h2database/h2/*` (folder names) | 9092 (H2 TCP default) |
| Oracle client | `which(sqlplus)`, `ORACLE_HOME` (redacted) | Windows reg `SOFTWARE\ORACLE\KEY_*`: `ORACLE_HOME_NAME` | 1521 |
| Redis, MongoDB | `redis-cli --version`, `mongosh --version` | - | 6379, 27017 |
Port check: one TCP connect to `127.0.0.1`, 0.2 s, no data sent; result `listening` / `closed`. It says only that
something listens there (finding text says so). Never a login, never a query, never a database file opened.

### 3.8 rex
- version (`launch.version()`), install folder (redacted), Python of rex, channel (from `where`).
- modes: the rows of `launch.modes(look())`, unchanged (rt, cli, wizard, ui, web, doctor with works/why).
- config files: path, exists, origin (as `ai-rex --show-config` prints it): `rex.config`, `container.toml`,
  `gateway.toml` (`parts.config_path()` rule: `AI_REX_GATEWAY` > install folder > built-in). Never their content.
- tool packages (plugins, design 2026-11-30 section 2.4): per root (install `tools/`, `AI_REX_TOOLS`, workspace
  `.ai-rex/tools/` only when trusted), folders holding `tool.toml`: name, version, enabled per `tools.enabled`.
  Built-ins by name. A: if the loader in `core/tools/registry.py` already lists them, call it instead.
- skills: count and names under the skill roots rex uses (A: reuse `core/skills` discovery).
- env NAMES that steer rex (`AI_REX_BACKEND`, `AI_REX_GATEWAY`, `AI_REX_TOOLS`, `REX_CONTAINER`): `set`/`not set`;
  values only for `AI_REX_BACKEND` (a backend name) and path-valued ones (redacted).

## 4. backend: kiko mode and kiko models

### 4.1 The mode line (first line of the section, shared with `rex doctor`)
Facts checked (V): rex imports `kikolib` (0.3.x) only as a CLIENT library (`http`, `retry`, `dotenv`, `factory`);
rex carries no kiko gateway in its process. `libkiko` is kiko's C library for the OpenWrt `kiko-wrt`; rex never
links it. `rexlib.gateway` is rex's own in-process router (classes, fallback, presets `kiko`, `anthropic`, ...).

Inputs: engine `rex rt ARGS` = `[backend] default` -> `[backend.NAME] base_url` from `ai-rex --show-config`; prompt
`rex rt` = the `gateway.toml` in effect, each model's preset/base_url (`rexlib.gateway.PRESETS`). Both are shown.
| line | condition |
|---|---|
| `kiko: EXTERNAL http://127.0.0.1:4000 (kiko-lite 0.4.0, pid 4242, started by tray)` | the base_url host is loopback and `GET /health` answers `ok`/`healthy`; version and pid from `GET /kiko/v1/status` when the token works, else `version ?` |
| `kiko: EXTERNAL http://127.0.0.1:4000 - not answering` | loopback base_url of a `kiko` backend/preset, no answer |
| `kiko: INTERNAL (in rex's process)` | reserved: a backend or preset that names an in-process kiko (none exists today) AND `importlib.util.find_spec` finds the module. Today this line never appears; a test pins that |
| `kiko: none - direct to <providers>, routed by rexlib.gateway in rex` | no target is a loopback kiko |
| `kiko: none - no backend configured` | neither file names a backend |
| `gateway at http://127.0.0.1:N is not kiko` | loopback, answers, but `/health` body is not kiko's |
A non-loopback base_url is never contacted with a token; it is shown redacted (`launch.display_url`) as `direct`.

"Started by" (best effort, label only, never a command line):
- if `/kiko/v1/status` ever carries a `launcher` field, that wins (proposal to kiko, decided technically; not
  required for this design);
- else the parent process of the reported pid: Linux `/proc/<pid>/stat` field 4, then `/proc/<ppid>/cmdline` matched
  for `kiko_chain` / `tray` / `systemd`; macOS `run([ps, -o, ppid=, -p, pid])` then `ps -o comm=`; Windows `ctypes`
  `CreateToolhelp32Snapshot` (exe name only): `kiko-tray*.exe` -> tray, `services.exe` -> service,
  `explorer.exe` -> by hand, `python*.exe` -> `a Python process (kiko_chain or tray)`.
- else `unknown`. Labels only: `tray`, `kiko_chain`, `service`, `systemd`, `by hand`, `a Python process`, `unknown`.

### 4.2 Models (read only through kiko's HTTP API; kiko.db is never opened)
Order: management route first, `/v1/models` as fallback.
1. `GET /kiko/v1/models` with `Authorization: Bearer <token>`. Fields shown per model (API-CONTRACT.md, V on paper,
   A live): `alias` (else `name`), `class` and `roles_text`, `full_id` (else `backend` + `/` + `upstream_model`),
   provider = `backend`, `context_window` / `max_output` as `1M` / `128k` / `?`, `enabled`, last ping =
   `last_ping_ok` + `last_ping_ms` + `last_ping_at` (`never` when null), key = `present`/`missing` from
   `key_present`. NOT shown, dropped at parse time: `key_hint`, `key_ref`, `own_key_ref`, `db_path`, `error` texts
   longer than 80 chars (cut).
2. Fallback `GET /v1/models` (when the token is missing, refused, or the route is 404/405): per `data[]` item `id`,
   `owned_by` / `kiko_backend` as provider, `kiko_upstream` as full id, `context_length`, `max_output_tokens`;
   class, enabled, ping shown as `?`, with the note `management API not used: <reason>`. This route may need the
   same key rex sends for chat: sysinfo sends the key named by the backend's `api_key_env` (or `KIKO_API_KEY` for
   the prompt), loopback only, and never shows it. 401 -> `up-auth, model list refused`.
3. Neither: `models: unavailable (<reason>)`.
Reasons are fixed words: `no token`, `token refused`, `route missing`, `not answering`, `timeout`, `bad answer`.

### 4.3 The management token (read the way kiko's tray does; V from API-CONTRACT.md and kiko `management.py`)
- Order: env `KIKO_API_TOKEN`; else first line of `<kiko home>/api-token`, where kiko home = folder of `KIKO_DB_PATH`
  when that env is set, else `~/.kiko`.
- Read only. sysinfo never creates the file (kiko's own `token_for` creates it; sysinfo must not copy that part).
- Sent only to `/kiko/v1/models` and `/kiko/v1/status`, only when the URL host is `127.0.0.1`, `::1` or
  `localhost`; never to `/health`, never to `/v1/models`, never through a proxy, never on a followed redirect.
- Never printed, logged, cached or put in JSON or in an exception text: the HTTP helper catches every error and
  returns a fixed reason word. The output shows only `token: env` / `token: file` / `token: none`.

## 5. Output

### 5.1 Text (example, values invented)
```
rex sysinfo: what is here (hints only, never use them for a security decision)
[where]
  os.system      Windows                     platform
  channel        cli                         declared in code
[summary]
  os             Windows 11 Enterprise 24H2 (build 26200.1234), AMD64
  machine        LENOVO 21HD, 13th Gen Intel(R) Core(TM) i7-1365U, 12 cores, 32 GB RAM
  disks          C: 120 GB free of 475 GB
[java]
  jdk 21.0.5     Eclipse Adoptium   ~/tools/jdk-21.0.5+11           dir
  jdk 1.8.0_432  Eclipse Adoptium   ~/tools/jdk8u432-b06            JAVA_HOME, PATH
  jre 1.8.0_202  Oracle             C:/Program Files (x86)/Java/jre1.8.0_202   registry
[ide]
  IntelliJ IDEA Ultimate 2025.3.1 (IU-253.29346.138)  Toolbox  runtime JBR 21.0.8
[backend]
  kiko: EXTERNAL http://127.0.0.1:4000 (kiko-lite 0.4.0, pid 4242, started by tray)
  rex rt ARGS: backend kiko -> http://127.0.0.1:4000/v1   rex rt: gateway.toml built-in, 3 models via kiko
  token: file   models (management API):
  alias   class   roles          full id                         ctx/out    on   last ping
  sonnet  SONNET  SONNET, CODER  anthropic/claude-sonnet-4-5     200k/64k   yes  ok 412 ms 2026-12-13 09:10
  fast    HAIKU   HAIKU          gemini/gemini-flash-lite-latest 1M/8k      no   never
```
Rows: two-space indent, fixed columns per section; findings as `! code: text`. Width cut at 120 chars.

### 5.2 JSON (inventory's envelope + rex fields)
```json
{"schema": "rex-sysinfo/1", "ok": true, "exit": 0,
 "findings": [{"severity": "warn", "code": "probe-timeout", "message": "section databases: mysql --version"}],
 "data": {
  "where": {"...": "today's container dict, unchanged"},
  "summary": {"os": "Windows", "os_version": "11 24H2", "build": "26200.1234", "arch": "AMD64",
              "maker": "LENOVO", "model": "21HD", "cpu": "...", "cores": 12, "ram_mb": 32512,
              "disks": [{"path": "C:/", "total_gb": 475, "free_gb": 120}]},
  "tools": [{"section": "java", "name": "java", "kind": "jdk", "version": "21.0.5", "vendor": "Eclipse Adoptium",
             "path": "~/tools/jdk-21.0.5+11", "source": "dir", "flags": [], "checked_at": "2026-12-13T09:10:00Z"}],
  "rex": {"version": "0.4.0", "modes": [{"mode": "rt", "works": true, "why": "..."}],
          "config_files": [{"name": "rex.config", "path": "~/rex/rex.config", "exists": true, "origin": "install"}],
          "tool_packages": [], "env": {"AI_REX_BACKEND": "set"}},
  "backend": {"kiko": {"mode": "external", "url": "http://127.0.0.1:4000", "status": "up", "version": "0.4.0",
                       "pid": 4242, "started_by": "tray", "token": "file", "models_source": "management"},
              "targets": [{"engine": "rt-args", "backend": "kiko", "url": "http://127.0.0.1:4000/v1"}],
              "models": [{"alias": "sonnet", "class": "SONNET", "roles": ["SONNET", "CODER"],
                          "full_id": "anthropic/claude-sonnet-4-5", "provider": "anthropic", "context_in": 200000,
                          "context_out": 64000, "enabled": true, "key": "present",
                          "last_ping": {"ok": true, "ms": 412, "at": "2026-12-13T09:10:00+00:00"}}]}}}
```
`tools[]` rows are inventory `tools` rows (+ CR-1 fields); `backend.kiko` is an inventory `gateways` row
(`last_status` = `status`), `backend.models` feed `endpoints` + `models` + `model_use` with `class_source = kiko`:
this is the kiko import format inventory 2.5 marked "to verify" (now verified against API-CONTRACT.md on paper).
`--section` keeps the envelope and only the named keys in `data`. The existing `--json` users read `data.where`.

## 6. Privacy (output may be pasted into a model)
One `redact` module, applied to every string before text, JSON or cache:
- home folder -> `~`; any other `<users root>/<name>/` (`C:/Users/x/`, `/home/x/`, `/Users/x/`) -> `<users>/<user>/`;
  the user name and the host name are replaced wherever they appear.
- env: never a value, except the allow-list `JAVA_HOME`, `ORACLE_HOME`, `MAVEN_HOME`, `M2_HOME`, `GRADLE_HOME`,
  `VIRTUAL_ENV`, `NVM_HOME`, `KIKO_DB_PATH` (paths, redacted), `SHELL`, `AI_REX_BACKEND`; key/token names only as
  `set`/`not set`.
- secret-shaped strings refused (`[refused]`): prefixes `sk-`, `ghp_`, `gho_`, `github_pat_`, `AKIA`, `xox`,
  `Bearer `, `-----BEGIN`; any run of 32+ base64/hex chars; any `user:pass@` in a URL (`display_url`).
- never: key values or hints, tokens, config file contents, process command lines, process lists, serials, MACs,
  IPs other than loopback, host name, user name, db contents.
- control characters stripped, every field cut at 120 chars (a hostile `product-info.json` cannot inject lines).

## 7. Code layout (stdlib only; file <= 500 lines, function <= 60, <= 7 parameters)
`ai_runtime_rex/cli/sysinfo.py` becomes the package `ai_runtime_rex/cli/sysinfo/` (`from ai_runtime_rex.cli import
sysinfo` keeps working): `__init__.py` (`main`, `gather`, `lines`, `config_path` kept), `probe.py` (the `Env`
record: `which`, `run`, `fs_root`, `registry`, `http_get`, `tcp_connect`, `clock`, `environ`, `platform`; deadline
pool; `Finding`), `redact.py`, `cache.py`, `machine.py`, `java.py`, `ide.py`, `python.py`, `tools.py` (shell, vcs,
node, build), `containers.py`, `databases.py`, `rexstate.py`, `kiko.py`, `render.py` (text + JSON). The launcher
stays light: no import of the engine (`ai_runtime_rex.core`); config comes from `ai-rex --show-config` (existing
`launch.show_config`, timeout lowered to 2.5 s for sysinfo).

## 8. Test plan (no real probing in unit tests)
- An autouse fixture in the sysinfo tests makes `subprocess.run`, `winreg.OpenKey`, `socket.create_connection` and
  `urllib.request.urlopen` raise: a probe that escapes the injected `Env` fails the test.
- Fake filesystem: `tmp_path` as root; the probe maps every absolute path through `Env.fs_root` (Windows and POSIX
  trees built in the same test, so all three OS paths are tested on any OS).
- Fake registry: a nested dict `{hive: {key: {value: data}}}` behind the `Env.registry` reader, 32/64-bit views.
- Fake runner: `{argv tuple: (rc, stdout, stderr, delay)}`; delay > timeout -> timeout path.
- Fake kiko: `http.server` on an ephemeral loopback port, routes `/health`, `/v1/models`, `/kiko/v1/status`,
  `/kiko/v1/models`, scripted answers (200, 401, 404, slow, garbage); it records request headers.

| # | test |
|---|---|
| T1 | redact: home, other users' folders, user name, host name, secret shapes, control chars, 120-char cut |
| T2 | summary per OS from fakes (Win 11 by build >= 22000, os-release, mac_ver); missing files -> fields `?` |
| T3 | java: release file wins; no release -> `java -version` stderr; dedupe of PATH/JAVA_HOME/registry/dir; javapath shim resolved; jre vs jdk; `java-home-missing`, `java-home-differs` |
| T4 | ide: product-info.json from Toolbox old/new layout, registry, /Applications; JBR listed as IDE runtime, not under java; broken json -> finding, no crash |
| T5 | python: PEP 514 registry, Store stub skipped, pyenv/uv folder versions, pyvenv.cfg, rex libs via fake metadata |
| T6 | maven/gradle versions from jar names, never `mvn -v` / `gradle --version` (runner asserts not called) |
| T7 | WSL list from fake Lxss registry; `--running` UTF-16-LE output decoded; hang -> state `unknown` |
| T8 | databases: registry/dirs/ports; port check sends no bytes (fake socket records) |
| T9 | kiko mode line: external up / not answering / not kiko / none-direct / none-unconfigured; INTERNAL never today |
| T10 | models via management (fields, ctx `1M`/`128k`/`?`, ping `never`); fallback to `/v1/models` on no token, 401, 404; neither -> unavailable |
| T11 | token: env beats file; file never created; sent only to `/kiko/v1/*` on loopback; not sent to `/health`, `/v1/models`, a non-loopback URL, or a redirect target; token string absent from text, JSON, cache, findings, exception texts |
| T12 | `key_hint`, `key_ref`, `db_path` never in any output |
| T13 | deadline: one probe sleeping 5 s -> report in < 3 s with `probe-timeout`; CREATE_NO_WINDOW set on Windows |
| T14 | cache: hit by (path, size, mtime), miss on mtime change, `--fresh`, corrupt file ignored, no live facts in it |
| T15 | CLI: `--section` filter and unknown name -> exit 2 listing names; `--json` envelope; existing tests updated to `data.where`; TUI dialog only `where` + summary + mode line |
| T16 | no non-stdlib import in the package; size rules |
| T17 | one real smoke test: `rex sysinfo --json --section summary,python` on the running OS returns os, cores, rex's python |

## 9. Step plan for the writer (tests first, one step = one commit, Opus review after each)
| step | content | done when |
|---|---|---|
| S0 | package split (`sysinfo.py` -> `sysinfo/`), `probe.py` (`Env`, deadline pool, `Finding`), `redact.py`, the no-real-probe fixture | old tests green unchanged; T1, T13 green |
| S1 | `machine.py`: summary + hardware | T2 |
| S2 | `java.py` | T3 |
| S3 | `ide.py` | T4 |
| S4 | `python.py` | T5 |
| S5 | `tools.py`: shell, vcs, node, build | T6 |
| S6 | `containers.py` (docker, podman, WSL) | T7 |
| S7 | `databases.py` | T8 |
| S8 | `rexstate.py`: modes, config files, tool packages, skills, env names | rex rows from fakes; no engine import (layering test) |
| S9 | `kiko.py`: mode line (shared with `rex doctor`), models, token | T9-T12; `rex doctor` backend row uses the helper |
| S10 | `render.py`, CLI options, JSON envelope, cache, TUI dialog, help text, docs | T14-T17; measured wall time on Windows and Linux recorded in the commit message |
| S11 | live check on the owner's machine with kiko running (owner-visible result, no code read needed) | output matches the tray's model list; no secret in the output (grep for the token's first 8 chars returns nothing) |
Later, separate task: when inventory v1.0 exists, replace S1/S5 generic probes with `inventory.snapshot()`; JSON
shape unchanged (T15 pins it).

## 10. Open questions for the owner
1. Show the machine's maker/model and CPU name in output meant for pasting into a model: yes/no? (default here: yes;
   host name and user name are never shown)
2. Database "running?" check by a TCP connect to 127.0.0.1 on the default ports: yes/no? (it touches nothing but
   the port; default here: yes)
3. Podman machine state runs `podman machine list` (can take about 1 s): 1) always 2) only with `--section
   containers` 3) never?
4. Scan `~/tools/*` for portable JDKs, Maven and Gradle (your habit of unpacked tools): yes/no?

Sources: rex worktree `C:\private\rex-wt-cli` branch `rex-cli` read 2026-12-13 (`ai_runtime_rex/cli/sysinfo.py`,
`launch.py`, `app.py` (grep), `ai_runtime_rex/core/__init__.py`, `rt/parts.py`, `rt/gateway.toml`,
`rexlib/rexlib/gateway/__init__.py`, `tests/test_rex_sysinfo.py`, `docs/CONNECTING-MODELS.md` (backend table),
`docs/design/2026-11-28-rex-architecture.md` (grep), `docs/design/2026-11-30-tools-and-plugins-plan.md`
sections 2.1, 2.4); inventory design `inventory-package-design-2026-12-11.md` (2026-12-11, read 2026-12-13);
kiko sources `C:\private\kiko-src` read 2026-12-13 (`docs/API-CONTRACT.md`, `embedded/README.md`,
`gateway/kiko_lite/management.py` token rule, `gateway/kiko_lite/app.py` `/health` and `/v1/models` routes);
an earlier machine-discovery comparison note (2026-11-02, ideas only: portable tools folder, JDK `release` file,
JAVA_HOME vs PATH); msinfo32 categories from memory (M); Windows registry key names, Toolbox layouts and
`product-info.json` fields from memory (M, marked A where a step depends on them).
