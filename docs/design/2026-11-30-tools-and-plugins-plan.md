# rex tools and the plugins above them: design and stages (revision 2)

Date: 2026-11-30. Author: claude-opus-5-5 (design only, no code). Repo read: `C:\private\rex`, branch
`refactor/ai-runtime-rex`, read-only. **V** = checked in the code at the place given; **A** = assumed, to be
checked in the stage that depends on it. Companion of `2026-11-30-subagents-plan.md` (the `task` tool).

## Changes vs first version

- **Two levels instead of "everything is a plugin".** Level 1 = **tools** (system software) loaded by rex; level 2
  = **plugins** (application software: orchestration 2, mail, tracker, librarian, writing) loaded by an application,
  never by rex. Rule of thumb: *one capability with permissions = tool; a workflow or behaviour = plugin.*
- What v1 called a "plugin" in rex is now a **tool package**. It holds tools and may carry skills; it no longer
  carries roles or slash commands (those are behaviour, level 2).
- **No A1 pack in rex, no editions in rex.** Tool packages live outside the rex repo: public ones in
  `ai-first-workspace/extensions/`, private company ones in the company repo `extensions/`. Each declares
  `visibility = "public" | "private"` in its manifest at birth.
- **Product roles stated:** rex = light synchronous vibe chat; an orchestrator application (on rex or on Claude Code) =
  asynchronous orchestrator. New section 5 names the few rex hooks the orchestrator needs (background, status, cancel, budget).
- **Search (`kb`) is a tool package**, public, one interface, SQLite FTS5 first with a fallback, Solr later.
- **Moved out of rex:** `orch2` recipe, Claude Code export of skills/agents, editions/packs of plugins, `goal`
  mode, librarian. The stdlib MCP server that serves a *tool package* stays in rex (it is how a level-1 tool
  reaches Claude Code).
- **Re-staged:** stage 1 is smaller (loader + built-in manifests + security manager; no seams, no packs).

## 0. Where we start (checked)

- **Tool contract exists.** `rexlib.tools.Tool` (V, `rexlib/rexlib/tools/base.py`): `name`, `schema`,
  `execute(**kw)`, `describe(args)`. `ToolRegistry` = instances + lazy factories, no global (V). Nothing in it needs
  to change to load tools from packages.
- **Tools are wired by hand in three places:** `core/agent/loop.py:192-233` `_init_default_tools`,
  `rt/parts.py:default_tools` (6 tools), `runtime/commands.py:70-74` (V). No discovery concept exists (V, grep).
- **The security manager knows tools by name.** `permissions/rules.py:116 classify()` maps name -> kind
  (`read | write | exec | network | mcp`), `:142 _subjects()` maps name -> rule subject; an unknown tool is `write`
  with subject `""` (V). Order deny > ask > allow > buffer > mode default; `PermissionGate.check` adds hooks and the
  asker (V, `agent/gate.py:211`). rexlib's loop takes `ToolPolicy(enabled, decide, ask)` (V,
  `rexlib/loop/options.py:71`); `rex rt` plugs `PermissionRules.evaluate` into `decide` (V).
- **Precedents:** skills = folder + `SKILL.md`, three roots, workspace root only with `workspace.trust` (V);
  `rexlib.storage` = protocol + `name -> factory` + contract suite (V); rexlib R10 "promote only when two apps use
  it" (V). Guard mode reaches the container through `GuardClient` `bash.exec`, `fs.read`, `fs.write` (V).
- rex has an MCP **client** only (V, `core/mcp`). An ACP server exists (`core/acp/server.py`, V file exists; its
  fit for section 5 is **A**). SQLite FTS5 works in the local Python (V, 3.50.4) but is a compile option.

## 1. Two levels

| | Level 1: **tools** (system software) | Level 2: **plugins** (application software) |
|---|---|---|
| What | one capability with permissions: bash, read, write, grep, webfetch, MCP; new: `pdf`, `sonar`, `kb` (search), `github` | a workflow: orchestration 2, mail, tracker, librarian, writing |
| Loaded by | rex runtime (tool loader) | an application (attacher) |
| Permissions | rex security manager, from the tool's manifest declaration | never its own: granted by the engine (rex security manager, or Claude Code permissions + hooks) |
| May contain | tools; skills that explain the tools | skills, agent roles, commands, hooks, *requests* for tools |
| Runs on | rex; Claude Code via `rex tool serve` (MCP, section 2.6) | rex and Claude Code, same folder |
| Repo | built-ins in rex; others in `ai-first-workspace/extensions/` (public) or the company repo `extensions/` (private) | aifw (public) or the orchestrator (private) |

A vibe coder installs rex plus a few tool packages (e.g. `pdf`, `sonar`) and has a complete tool, with skills,
**without an application**. Someone who wants teams and workflows adds applications on top. rex never imports level 2.

## 2. Level 1: the tool package (rex scope)

### 2.1 Folder and manifest

```
<somewhere>/extensions/sonar/
  tool.toml            manifest (stdlib tomllib)
  sonar_tool.py        entry: register(ctx) -> list[Tool]
  skills/<x>/SKILL.md  optional: how to use these tools (rex and Claude Code read the same format)
  tests/               pytest, run by the shared contract runner
  README.md            what it does, how to run its tests (human + small model)
```

```toml
name = "sonar"                 # [a-z][a-z0-9]{1,20}; tool names are "<name>_<tool>"
version = "0.2.0"              # SemVer of the package
api = 1                        # tool API major
visibility = "public"          # public | private - set at birth, changed only by a reviewed commit
owner = "..."                  # copyright holder (see owner question 1)
licence = "MIT"
requires = { rex = ">=0.4,<0.5", binaries = ["sonar-scanner"] }   # binaries checked by `rex doctor`
entry = "sonar_tool:register"
config = ["sonar.url", "sonar.project"]        # only config keys it may read
env = ["SONAR_TOKEN"]                          # only env names it may read; never given to the model or bash

[[tool]]
name = "sonar_issues"
kind = "network"                               # read | write | exec | network | mcp
subject = "url:sonar.url"                      # arg:<name> | path:<arg> | url:<arg or config key>
[[tool]]
name = "sonar_scan"
kind = "exec"
subject = "path:project_dir"
kind_by = { arg = "mode", read = ["dry"], default = "exec" }   # optional

[rules]                                        # suggested rules: only ask/deny, never allow
ask = ["sonar_scan"]
```

Unknown keys are refused (as role files). `visibility` is enforced where it matters: the public tree
(`ai-first-workspace/extensions/`) has a test that fails on any `private` manifest, and `rex tools pack` refuses
to mix public and private packages in one zip.

### 2.2 Built-ins get manifests, not moves

bash, read, write, edit, grep/glob, webfetch, websearch, skills, mcp get a manifest plus a 5-line entry that
returns the existing class, inside `ai_runtime_rex/tools/builtin/`. Code moves only when there is a reason. Their
security stays in today's name branches in `rules.py` until a verdict-equality test shows the manifest declaration
gives identical verdicts (then the branch may go; not required).

### 2.3 How the security manager grants or denies

1. `classify()` and `_subjects()` first look up a **declaration table** the loader filled from manifests before the
   session. The gate **never calls package code to decide**.
2. Declarations can only make things **stricter**: undeclared tool or unknown kind = `write`, subject `""` (today's
   rule). A package cannot declare `allow`.
3. Rule grammar unchanged: `sonar_*` addresses a package; `sonar_scan(src/**)` matches the path subject; `url:`
   reuses webfetch's `domain:` match.
4. User deny always wins; the package's suggested ask/deny rules are appended (narrowing only).
5. Tool set + schema hash frozen at session start and written to the session record; enabling a package
   mid-session is a declared change, never silent.

### 2.4 Discovery and loading

| # | Root | Loaded when |
|---|---|---|
| 1 | `<install>/tools/` (packs unpack here; one-folder install) | named in `tools.enabled` |
| 2 | `AI_REX_TOOLS` (path list; dev checkouts of `extensions/`) | same |
| 3 | `<workspace>/.ai-rex/tools/` | only with `workspace.trust` **and** named in `tools.enabled` |
| 4 | built-ins in the package | always, unless in `tools.disabled` |

First hit by name wins; built-ins last so a same-named package can replace one (e.g. a hashline `edit`).
No `entry_points`, no pip. Load = `importlib` of the entry with the folder on `sys.path` for that import only; a
load error skips the package with one stderr line. `requires.rex` / `api` mismatch skips with a reason; rex loads
`api 1` now and keeps the previous major one minor with a warning.

### 2.5 Seams (from stage 3)

`register(ctx)` gets its config keys, env values, workspace path, a logger and the seams `ctx.fs`, `ctx.exec`,
`ctx.http`, `ctx.storage`. Locally they run on the host; in guard mode `fs`/`exec` go through `GuardClient`. A
`read` tool gets a read-only `fs` and no `exec`; no `network` kind = no `http`. **Honest limit:** a package is
Python in the rex process; seams keep honest code honest, they do not contain hostile code. Trust = who installed
it (install folder + `tools.lock` sha256 per file); a package nobody vouches for runs out of process via 2.6.

### 2.6 `rex tool serve`: tool packages on Claude Code

A stdlib MCP stdio server, `python -I -m ai_runtime_rex.tools.mcp_serve <package folder>`, serves one package's
tools with local seams. In Claude Code they appear as `mcp__<pkg>__<tool>` and Claude Code's permissions apply; the
package's suggested ask/deny rules are printed as settings lines. The same server runs an untrusted package out of
process for rex. This is level 1 (it serves tools); turning skills/roles into a Claude Code plugin folder is level 2.

### 2.7 Tests

(a) Contract suite `run_tool_contract(folder)` (like `rexlib.storage.contract`): manifest valid, names prefixed,
schemas valid, every declared tool returned, `describe` works, a `read` tool with fake seams never touches
`exec`/`http`/write. (b) The package's own `tests/`. (c) Verdict-equality for any built-in whose name branch is
replaced. (d) `test_layering.py`: packages import only stdlib, rexlib public names and `ai_runtime_rex.tools.api`.

## 3. Search tool package `kb` (public, `ai-first-workspace/extensions/kb`)

One interface, the `rexlib.storage` pattern: protocol + `name -> factory` + contract suite.

```python
@dataclass(frozen=True)
class Doc:   id: str; title: str; body: str; source: str; url: str = ""; updated: str = ""; fields: dict = ...
@dataclass(frozen=True)
class Query: text: str; filters: dict = ...; limit: int = 10; offset: int = 0
@dataclass(frozen=True)
class Hit:   id: str; score: float; title: str; snippet: str; source: str; url: str
class SearchBackend(Protocol):
    def search(self, q: Query) -> list[Hit]: ...
    def index(self, docs: Iterable[Doc]) -> int: ...   # upsert; read-only backends raise
    def delete(self, ids: Iterable[str]) -> int: ...
    def stats(self) -> dict: ...
    def close(self) -> None: ...
open_search("sqlite:///<path>")  |  open_search("solr+https://host/solr/<core>")
```

| Backend | When | Notes |
|---|---|---|
| SQLite FTS5 (stdlib) | first | one file per knowledge base; `bm25()`, `snippet()`; user text turned into quoted terms before `MATCH`; FTS5 checked at open; ~60-line pure-Python BM25 fallback when FTS5 is missing |
| Solr over HTTP (`urllib`) | later | edismax `/select`; read-only by default; auth from env; kind `network`, subject = Solr host. The backend is generic (public); A1 hosts and cores are private config |
| others | later | OpenSearch/Elasticsearch, PostgreSQL full text; no embeddings until a stdlib way is worth it |

Tools: `kb_search(query, kb, filters)` (kind `read` for SQLite, `network` for Solr) and `kb_index(folder, kb)`
(kind `write`, asks; Markdown/HTML/text chunked by heading). Hits are data in the tool-result wrapper, sources
listed. The **librarian** and support bots that use `kb_search` are level-2 plugins (applications).

## 4. Level 2: plugins (out of rex scope, applications)

Recorded here only so the boundary is clear; designed in applications, not in rex.

- **Format:** the Claude Code plugin folder shape (skills, agents, commands, hooks) plus a small manifest that
  lists the **tools it needs** (by name, level 1) and the ask/deny rules it suggests. It requests; it never grants.
- **Attaching is applications's job:** on Claude Code the attacher installs the folder and writes permission and hook
  settings; on rex it points the skills and roles roots at the folder and appends the rules. Same plugin, both
  engines; the engine's own security decides (rex security manager, or Claude Code permissions + hooks).
- **Plugins:** `orch2` (test-writer + code-writer + read-only reviewer + foreman, on the `task` tool), mail,
  tracker, librarian (uses `kb_search`), writing, later `goal` mode with circuit breakers.
- rex provides the engine pieces they use: tools, skills, the `task` tool and roles mechanism (subagents plan), and
  the hooks in section 5. Nothing else.

## 5. Product roles and the rex hooks the orchestrator needs

- **rex runtime = synchronous vibe chat:** prompt -> work -> result -> prompt; the prompt is busy while it works.
  Less work per turn, cheaper. This stays the default and the only UX rex itself ships.
- **orchestrator application (on rex or on Claude Code) = asynchronous orchestrator:** the chat is almost always free; many teams run
  in parallel on several projects; the chat is for ideas and results.

the orchestrator needs from rex only a **controller channel** to run one rex session headless, and it is the same JSON-lines
channel the subagents plan already designs for child processes (section 4 there), so rex gets one protocol, not two:

| Hook | Minimal form in rex | Source |
|---|---|---|
| headless run | `rex run --channel` reads `start{brief, workspace, budget, tools, rules}` from stdin, writes events + `result` | child entry, subagents plan step 2-3 |
| background sub-agents | `task` with `background=true`, read-only, cap `max_parallel` | subagents plan step 6 |
| status | `event{kind: tool_start|tool_end|turn|usage}` lines; `list()` of children | subagents plan sec. 4 |
| cancel | `cancel` message; 3 s grace, then kill tree | subagents plan sec. 4 |
| budget | `Budget` in `start`; `usage` events; stop with status `budget` | rexlib `RunResult`, subagents plan sec. 1 |
| asks | `ask` events answered by the controller, or auto-deny "no human to ask" | subagents plan sec. 2.6 |

Not in rex: queues, scheduling across projects, team state, notifications, the free chat. Those are the orchestrator's. On
Claude Code the orchestrator uses Claude Code's own background agents and hooks for the same roles.

## 6. Ideas taken from the experimental systems

| Idea | Used as | Stage |
|---|---|---|
| Permission pipeline that only tightens (CodeWhale) | declarations only stricter, no `allow`, unknown = write | 1 |
| Pinned prefix + capsule (CodeWhale, Reasonix) | tool set + schema hash frozen and recorded | 1 |
| BM25 fallback (Reasonix) | `kb` without FTS5 | 2 |
| Swappable seams (DeepSeek Harness) | `ctx.fs/exec/http/storage`; one swap = guard | 3 |
| Hash-checked guard (CodeWhale) | `tools.lock` | 3 |
| Project-trust gate (Pi) | workspace tool packages need trust + enable | 3 |
| Hashline edits (Grok Build) | alternative `edit` package: proves a built-in can be replaced | later |
| Receipts (CodeWhale) | rex session record; a report plugin is level 2 | later |

Not taken: a plugin framework, a marketplace, kernel sandbox profiles (the guard container is the boundary).

## 7. Stages (by value per token)

Rules: one writer, separate tester, review by a different model; files <= 500 lines, functions <= 60, <= 7
params; stdlib only; docs in the same commit. A tool package becomes a rex built-in only after two real uses.

| Stage | Scope | Done when | Size |
|---|---|---|---|
| **1. Tool loader + built-in manifests + security manager** | `tools/{api,manifest,loader}.py`; manifests for the 9 built-ins (no code moved); the 3 wiring sites call `load_tools(config, workspace)`; declaration table in `rules.py`; `/tools` shows package + version; one tiny example package in `tests/` with a `read` and an `exec` tool | `rex rt` and `ai-rex` start with exactly today's tools; `tools.disabled = ["webfetch"]` removes it; the example package loads from `AI_REX_TOOLS`; its `exec` tool asks in local mode and is denied by a user `deny` rule; an undeclared tool is treated as `write`; all existing permission tests green unchanged | ~3 files, ~350 code + ~300 test; 2 runs |
| **2. `kb` search package** (public, `extensions/kb`) | protocol, `BACKENDS`, contract suite, SQLite FTS5 + BM25 fallback, `kb_search`, `kb_index` | a question over an indexed folder returns ranked hits with sources in `rex rt`; contract green on FTS5 and fallback | ~5 files, ~500 + ~350 test; 3 runs |
| **3. Seams, lock, trust** | `ctx.fs/exec/http/storage`, guard routing, `tools.lock`, workspace-root trust gate, `visibility` checks, `rex tools pack/install` (zip of tool folders) | a `read` tool cannot reach `exec`; guard mode runs a package's `exec` in the container; a changed file is refused with a reason; a private package cannot enter a public zip | ~4 files, ~450 + ~350 test; 3 runs |
| **4. `rex tool serve` (MCP)** | stdlib MCP stdio server for one package | `kb` works from Claude Code (second real use of `kb`); the same server runs a package out of process for rex | ~2 files, ~350 + ~200 test; 2 runs |
| **5. Further tool packages** | one run each: `github` minimal (public), `sonar` remote read, `pdf`, `sonar` local (exec), `kb` Solr backend; public/private per owner question 1 | each passes the contract suite and one real use | ~300-500 lines each; ~8 runs over time |
| **6. Controller channel for the orchestrator** | `rex run --channel` on the child protocol; needs subagents plan steps 1-4 and 6 | the orchestrator starts two rex sessions on two projects, sees status, cancels one, the other stops at its budget | ~2 files, ~300 + ~250 test; 2 runs |

Order: 1 first (the rest needs it); 2 before 3 because `kb` with SQLite needs only `read`; 3 before any `exec` or
`network` package in 5; 6 waits for the subagents plan.

**Out of rex scope (applications):** level-2 plugin format and attacher (Claude Code + rex), `orch2`, mail, tracker,
librarian, writing, `goal` mode, Claude Code export of skills/agents, editions/packs of plugins, async UX,
cross-project scheduling, team state.

## 7a. Packaging: one installer per mode

Decided 2026-11-30. Today `packaging/` builds one deb and one Windows zip with everything; this splits it.

| Package | Contains | Depends on |
|---|---|---|
| `rex-runtime` | core library + tool loader + built-in tools; enough for IntelliJ (ACP/JSONL) and vibe use; target about 30 MB | nothing |
| `rex-tui` | terminal UI; must run on a plain BSD/Linux terminal without any GUI | runtime |
| `rex-ui` | desktop GUI | runtime |
| `rex-web` | web server and page | runtime |
| tool packages (`sonar`, `pdf`, `kb`, ...) | one package each, installed on top | runtime |

Each format (Windows zip, deb, tar.gz) is built per package. Dependency direction is one way: modes and tool
packages depend on the runtime; the runtime never imports a mode; modes do not depend on each other.

See section 8 for the PyPI packages, `rex install` and the indexes.

Stage: after stage 1 (the tool loader defines where add-on packages land) and before publishing v1.

## 8. Owner decisions (2026-11-30)

1. **Ownership answered, no open question.** Tool code written at work belongs to the company and lives in the
   company repo. It is private (`visibility = "private"`); public tools are written separately.
2. **Packaging.** PyPI packages `rex-runtime`, `rex-tui`, `rex-ui`, `rex-web`, `rex-tool-<name>`, and also a
   built-in `rex install <mode|tool>` / `rex uninstall` that downloads and unpacks the wheel with the standard
   library (no pip, no venv for the user). Both paths install the same packages and uninstall cleanly.
3. **Indexes.** Public packages on pypi.org; private ones only on the company's internal PyPI repository
   (Artifactory PyPI repo; fallback: a static PEP 503 folder on an internal web server). `rex install` takes an
   ordered list of indexes from config. The manifest field `visibility = "private"` is enforced: the publish script
   refuses to upload a private package to a public index.
4. **Tool plus skill.** A tool package may carry a tool and a skill (`SKILL.md`, same format as Claude Code
   skills). On rex, `rex install sonar` installs both. On Claude Code the skill installs directly and the tool is
   exposed via MCP (`rex tool serve`, stage 4). Applications (orchestrator, aifw) install plugins the same way by
   package name (`<app> install PKG`, `<app> uninstall PKG`).
5. **Known bug, fix before the next release.** Current installers do not ship `py_vision_free`, so `rex cli`
   fails on an installed copy (from the installer feasibility study).
6. **Later, after v1 (stability first).** Faster start: one process instead of 4 in the launcher, lazy imports,
   precompiled `.pyc`. Optional embedded Python for a no-install folder. No compiling to native code (readability
   rule).
7. **Later examples, once rex is stable.** An embedded chat/librarian on the rex runtime with only a
   security-manager config; devops/tester examples using sonar + bash + existing tests that write a report.

---

Sources: `C:\private\rex` working tree read 2026-11-30 (`rexlib/rexlib/tools/{base,registry}.py`;
`rexlib/rexlib/loop/options.py`; `rexlib/rexlib/storage/`; `ai_runtime_rex/core/permissions/rules.py`;
`ai_runtime_rex/core/agent/{gate,loop}.py`; `ai_runtime_rex/core/skills/`; `ai_runtime_rex/core/trust.py`;
`ai_runtime_rex/core/guard/methods.py`; `ai_runtime_rex/core/acp/` (listing only); `ai_runtime_rex/rt/parts.py`;
`runtime/commands.py`; `tests/test_layering.py`; `docs/design/2026-11-29-rexlib-1.0.md`), as recorded in the first
version of this document, 2026-11-30; `2026-11-30-subagents-plan.md` (2026-11-30);
`C:\private\research\ideas-for-rex-2026-11-30.md` (2026-11-30, via the first version); owner decisions 2026-11-30;
local check of SQLite FTS5, 2026-11-30.
