# Security manager and capabilities: one gate, typed actions, add-ons per capability

Date: 2026-12-04. Author: claude-opus-5-5 (design only, no code). Builds on
`2026-11-30-tools-and-plugins-plan.md` (P) and on an architecture review done today (R). File:line references
marked R come from that review and are re-checked by the step that touches them.

## 1. Principles

1. **One gate.** One security manager (SM) per session, built and frozen at start. Every front-end (`rex rt`,
   `rex cli`, `ai-rex`, `/tool`, MCP serve, sub-agents) calls `SM.check(action)`; nothing runs a tool around it.
2. **Typed actions, typed rules.** The gate decides on `Action(name, subject, kind)` records, never on a joined
   string. A rule names an action and a subject pattern of the right type.
3. **Order deny > ask > allow > default; default is DENY.** Unknown tool, unknown action, undeclared kind = deny.
4. **The system knows what it may use.** Work is asked for by capability (`compiler.run`, `build.test`,
   `vcs.push`), not by command line. A capability is an interface; backends are add-ons with a manifest that says
   which binary, which actions, which profiles, how it is detected.
5. **Two levels (P section 1).** Level 1 add-ons = system software, loaded by the engine through the SM. Level 2
   plugins = application software, loaded by an application on top of the engine; the engine only grants them
   permissions. Plugins request actions; they never grant.
6. **bash is the door in the field.** Last resort, always asks, never allowed by a pattern, refused in
   non-interactive runs. Nothing that has a capability may be done through bash.
7. **Narrowing only.** Manifests, plugins, MCP servers and workspace files may add ask/deny, never allow. Only the
   profile chosen at start and the user's own config can allow.
8. **Small and readable.** One decision function, one rule store, one "always" memory; files under 500 lines.

## 2. Layers

```
 front-ends:  rex rt (line mode, library)   rex cli (TUI app)   ai-rex   MCP serve
                     \                          |                   /
 level 2 plugins (loaded by an application: orchestration, tracker, librarian, writing)
                     \  request actions          |
 engine core:  agent loop -> tool call -> Action -> SM.check -> capability registry -> add-on -> backend
                                             |                         |
                                   profile + rules (frozen)     manifests + detection (frozen)
                                             |                         |
                                   identity (base capability: accounts, secrets handed to add-ons only)
 level 1 add-ons: fs, web, vcs/git, compiler/javac|gcc|clang|rustc, build/mvn|gradle|cargo|make,
                  analysis/sonar, issues/jira|github, mail/imap|pop3|smtp|outlook|gmail|msgraph, pdf, kb, shell (last resort)
```

| Layer | One-line definition |
|---|---|
| Engine core | The agent loop and session: turns model tool calls into `Action` records and runs the granted ones. Knows no backend. |
| Security manager | Pure function `check(action) -> allow / ask / deny + reason` over the frozen profile, rules and hooks; asks through the front-end's asker; records every verdict. Never calls add-on code to decide. |
| Capability registry | Table built at start from manifests: capability -> interface -> detected backends -> actions they serve. Answers "what may this session use" and "which backend runs it". |
| Identity | Base capability next to the SM, used by the registry: who am I (work, personal, ...), which account per service, credential lookup. The only way any add-on gets a secret; the value goes engine -> add-on, never to the model; every use is logged (service, add-on, time, no value). |
| Logging | Base service under everything, configured like log4j: named loggers per layer and add-on (`rex.engine`, `rex.sm`, `rex.identity`, `rex.addon.mail.imap`, `plugin.<name>`), level inherited from the parent name. Two audit streams (SM decisions, identity uses) are not subject to levels. Secrets are redacted before any appender. |
| Add-on (level 1) | One backend of one capability: a folder with a manifest and an entry; runs only through the exec/fs/net seams the session gives it. |
| Plugin (level 2) | An application feature (skills, roles, commands, hooks) attached by an application; carries a list of actions it needs; gets nothing it was not granted. |
| `rex rt` | The light synchronous runtime: line-mode REPL and the `lib_runtime_rex` library others embed. Core capabilities only; providers come from the embedding app. |
| `rex cli` | The full interactive application (TUI) on the same engine. Adds the provider add-ons (github, sonar, outlook/gmail/msgraph mail). |

## 3. Action catalogue

An action name is `<capability>.<op>`. Subject types: `path` (workspace-relative, normalised, symlinks resolved),
`url` (scheme+host+path, redirects re-checked), `repo` (path + remote name + ref), `project` (build root),
`server` (MCP `server:tool`), `cmd` (shell only). Kinds: `read`, `write`, `exec`, `network`, `publish`.

| Action | Subject | Kind | Default verdict | Notes |
|---|---|---|---|---|
| `fs.read`, `fs.search` | path | read | allow in workspace, deny outside | grep/glob are `fs.search` |
| `fs.write`, `fs.edit`, `fs.delete` | path | write | ask | `fs.delete` never allowed by pattern |
| `web.fetch`, `web.search` | url | network | deny (opt-in) | each redirect hop is a new check |
| `vcs.read` | repo | read | allow | status, log, diff, show, blame: one list, in the vcs add-on |
| `vcs.commit`, `vcs.branch` | repo | write | ask | the commit message is an argument, never a subject |
| `vcs.sync` | repo | network | deny (opt-in) | fetch, pull, remote add/set-url |
| `vcs.push` | repo | publish | deny (opt-in, always asks) | covers tags and force; force is a separate flag shown in the ask |
| `compiler.run` | project | exec | ask | `lang`, `target` are arguments |
| `build.run`, `build.test` | project | exec | ask | goal list checked against the manifest |
| `analysis.scan` | project | network | deny (opt-in) | sonar |
| `issues.read` / `issues.write` | url | network / publish | deny (opt-in) | jira, github |
| `mail.get`, `mail.draft` / `mail.send` | server | network / publish | deny (opt-in) | get = fetch/list/read; send always asks; transport-neutral |
| `pdf.read`, `kb.search` | path | read | allow | |
| `identity.whoami`, `identity.list` | service | read | allow | names and account ids only, never a secret |
| `identity.use` | service | read (secret) | allow only for identities the profile lists and the add-on's manifest declares; else deny | engine-internal: called by the registry for an add-on, not a model tool; secret handed to the add-on only; logged without the value |
| `mcp.call` | server | per server declaration, never looser than `network` | ask | a server's "read-only" claim is not trusted (R) |
| `agent.task` | role | exec | ask | child gets a narrower profile, never wider |
| `shell.exec` | cmd | exec | ask, never allow | deny when no asker; deny if the first word is a claimed binary (section 4) |

## 4. Capability interfaces, manifests, detection

A capability interface is a short Python protocol in the engine (`identity`, `compiler`, `build`, `vcs`, `issues`,
`mail`, `analysis`, `pdf`, `kb`, `fs`, `web`, `shell`) with typed ops. The model sees one tool per capability
(`compiler` with `op = run`, `lang`, `target`, `args`), not one per backend. The SM checks `compiler.run` on the
`project` subject; the registry then picks the backend: config pin (`[capabilities.compiler] java = "javac"`) or
the first detected backend in manifest priority order. No backend detected = the op is absent from the schema.

The manifest extends P section 2.1 `tool.toml` with a `[capability]` table; unknown keys are refused.

```toml
name = "javac"                  # add-on name
version = "0.1.0"
api = 1
visibility = "public"
licence = "MIT"
entry = "javac_addon:register"

[capability]
provides = "compiler"           # interface it implements
langs = ["java"]
priority = 10                   # lower wins when several are detected
profiles = ["exec", "ci"]       # profiles that may use it at all
claims = ["javac", "java"]      # binaries bash may not run while this add-on is present
logger = "rex.addon.compiler.javac"   # every add-on declares its logger name under rex.addon.

[detect]                        # run once at start, cached in the session record
binary = "javac"
env_home = "JAVA_HOME"          # tries $JAVA_HOME/bin first, then PATH
version_cmd = ["javac", "-version"]
version_re = 'javac (\d+)'
min_version = "17"

[[action]]
op = "run"                      # compiler.run
argv = ["javac", "-d", "{out}", "{target}"]   # argv list, no shell; {x} only from validated args
reads = ["{target}"]            # paths the SM also checks as fs.read
writes = ["{out}"]              # paths the SM also checks as fs.write
```

```toml
name = "mvn"
version = "0.1.0"
api = 1
visibility = "public"
licence = "MIT"
entry = "mvn_addon:register"

[capability]
provides = "build"
priority = 10
profiles = ["exec", "ci"]
claims = ["mvn", "mvnw"]
markers = ["pom.xml"]           # detected per project root, not only per machine

[detect]
binary = "mvn"
prefer_wrapper = "mvnw"         # project wrapper first if present and the workspace is trusted
version_cmd = ["mvn", "-v"]
version_re = 'Apache Maven (\S+)'

[[action]]
op = "test"                     # build.test
argv = ["mvn", "-B", "-o", "test"]     # offline by default
[[action]]
op = "run"                      # build.run
argv = ["mvn", "-B", "-o", "{goals}"]
goals = ["compile", "package", "verify", "clean"]   # "deploy", "release:*" are not offered
network_op = { flag = "online", action = "build.run", extra_kind = "network" }   # drops -o, needs network in profile
```

The `mail` capability is transport-neutral: `mail.get` (fetch, list, read), `mail.draft`, `mail.send`. Backends are
add-ons like the compilers: `imap`, `pop3`, `smtp` (stdlib `imaplib`, `poplib`, `smtplib`; no dependencies),
`outlook` (Windows, local client), `gmail` (IMAP/SMTP or its API), `msgraph` (Exchange Online), or any other
manifest + adapter. Credentials come only through `identity`, never from a manifest or config. TLS is required (IMAPS,
POP3S, SMTPS or STARTTLS); plain-text auth is refused unless the host is loopback.

```toml
name = "imap"
version = "0.1.0"
api = 1
visibility = "public"
licence = "MIT"
entry = "imap_addon:register"

[capability]
provides = "mail"
ops = ["get", "draft"]          # draft = APPEND to the Drafts folder; send is the smtp add-on
priority = 20
profiles = ["exec", "ci"]
config = ["mail.imap.host", "mail.imap.port", "mail.imap.user"]
logger = "rex.addon.mail.imap"
identities = ["mail.imap"]      # services it may ask `identity.use` for; never a secret value here
tls = "required"                # implicit TLS or STARTTLS; plain auth only for loopback hosts

[detect]
module = "imaplib"              # stdlib: always present; config keys decide if it is offered
```

**Identity** is the base capability every other add-on depends on (mail, vcs remotes, github, sonar, issues,
package registries). Ops: `whoami` (active identity: work, personal, ...), `list` (identities, services and account
names, no values), `use(service)` (credential lookup). Backends are add-ons: Windows Credential Manager, Linux
Secret Service/libsecret (or a keyring file), macOS Keychain, and a 0600 file store as fallback. An add-on declares
`identities = [...]` in `[capability]`; the registry calls `identity.use` for it, the SM checks the service against
the manifest and the profile, and the secret goes straight to that add-on's adapter, never into a tool result,
the transcript or the log. The log line is service, add-on, time.

**Logging** is stdlib `logging` only; one `[logging]` TOML section is turned into a `dictConfig`. Levels trace
(custom, below debug), debug, info, warn, error; a logger without a level inherits its parent's; root defaults to
`info`. Setting `debug` gives debug and above, a higher level gives only that and above. `REX_LOG` overrides for
quick debugging (`REX_LOG=debug` or `REX_LOG=rex.addon.mail=debug,rex.sm=trace`). Rules: a redaction filter on
every handler removes secrets, tokens and identity values before any appender writes (tested with planted values);
`audit.sm` (every verdict) and `audit.identity` (service, add-on, time) are separate streams with their own file,
not affected by any level or by `REX_LOG`; model and tool output is logged only at debug and truncated (default
2000 chars).

```toml
[logging]
root = "info"
appenders = ["console", "file"]        # default: human text; add "json" for machines; syslog/journald, eventlog optional
pattern = "%d{yyyy-MM-dd HH:mm:ss.SSS} %-5level %-11logger [s=%session t=%turn a=%action %role] %msg %duration"
file = { path = "~/.ai-rex/logs/rex.log", max_mb = 10, keep = 5 }
# json = { path = "~/.ai-rex/logs/rex.jsonl", max_mb = 10, keep = 5 }   # opt-in, for Elasticsearch / Loki
truncate = 2000                        # chars of model/tool output at debug

[logging.loggers]
"rex.sm" = "warn"
"rex.addon.mail" = "debug"             # covers rex.addon.mail.imap, .smtp, ...
"plugin.librarian" = "error"

[logging.audit]                        # always on; only the location can be changed
path = "~/.ai-rex/logs/audit.log"      # human text, same pattern; audit.jsonl beside it, same schema
```

**The default log is for humans:** one readable line per event, log4j PatternLayout style, ids short and inline
(the `pattern` above, configurable like PatternLayout), e.g.
`2026-12-04 18:22:01.123 INFO  rex.sm      [s=7f3a t=3 a=17 hans] allow vcs.read(status) 12ms`.

**Event schema (fixed, shared with the future Java engine).** The text pattern and the opt-in JSON-lines appender
(one event per line, for Elasticsearch or Grafana Loki) carry the same fields; JSON is never the default. Audit
streams are written in both forms (text for people, JSON for shipping). The Java engine (SLF4J with
logback or log4j2, configured by hand, a JSON encoder, MDC for the ids) writes the same field names, so one
dashboard serves both. Fields, snake_case, absent when not known (never renamed, only added):

| Field | Meaning |
|---|---|
| `ts` | UTC ISO 8601 with milliseconds |
| `level`, `logger`, `msg` | `TRACE`..`ERROR`, logger name, message text (redacted) |
| `engine`, `engine_version` | `rex-py` or `rex-java`, version |
| `session_id`, `turn_id`, `action_id` | correlation ids; the SM verdict and the add-on run of one action share `action_id` |
| `role`, `profile`, `identity` | agent role, active profile, identity name (never its value) |
| `action`, `capability`, `backend` | e.g. `build.test`, `build`, `mvn` |
| `subject` | redacted, truncated subject |
| `verdict`, `reason` | `allow` / `ask` / `deny` and why (SM events) |
| `outcome`, `exit_code`, `duration_ms` | `ok` / `error` / `cancelled`, exit code, duration |
| `stream` | `log`, `audit.sm` or `audit.identity` |

The redaction filter runs before every appender, the JSON one included.

Detection runs once at session start (stdlib `shutil.which`, the version command with a 5 s timeout, no shell),
fills the registry, and is written to the session record. `rex doctor` prints the table: capability, backend,
binary path, version, profiles, status. Add-ons run only through the session's exec seam (local or guard
container); the add-on never chooses guard vs local itself (R).

## 5. Profiles as action sets

A profile is a named set of actions with a verdict each (`allow` or `ask`); an action not in the set is denied.
User rules may add deny/ask anywhere and allow only inside the profile. Chosen at start, frozen, written to the
session record; changing it means a new session.

| Profile | Contents |
|---|---|
| `read` | `fs.read`, `fs.search`, `vcs.read`, `pdf.read`, `kb.search` (allow) |
| `write` | `read` + `fs.write`, `fs.edit`, `vcs.commit`, `vcs.branch` (ask; allow by path rule possible) |
| `exec` | `write` + `compiler.run`, `build.run`, `build.test`, `agent.task` (ask), `shell.exec` (ask) |
| `+network` (opt-in) | `web.fetch`, `web.search`, `vcs.sync`, `analysis.scan`, `issues.read`, `mail.get`, `mail.draft`, `mcp.call` |
| `+publish` (opt-in) | `vcs.push`, `issues.write`, `mail.send` - always ask, even with an allow rule |
| `ci` | `exec` with every ask turned into deny except declared build/test ops; no `shell.exec` |

Each profile also lists the identities it may use (`identities = ["work:github", "work:mail.imap"]`); an
identity not listed is denied even if an add-on declares it. Sub-agents take a profile no wider than the parent's (subagents plan). The legacy role table
(`extras/permissions/policy.py`, R) becomes profile definitions or is deleted.

## 6. `rex rt` vs `rex cli`

| Capability | `rex rt` (library, light) | `rex cli` (application) |
|---|---|---|
| identity (OS keystore backends + 0600 file fallback) | yes | yes |
| fs, web, vcs (git), shell | yes | yes |
| compiler, build (javac, gcc, clang, rustc; mvn, gradle, cargo, make) | yes, if detected | yes, if detected |
| pdf, kb | yes (add-on installed) | yes |
| mail | interface + stdlib `imap`, `pop3`, `smtp` backends (no app needed) | same + `outlook`, `gmail`, `msgraph` providers |
| issues | interface only | jira and github add-ons |
| vcs remote host (github PRs, checks) | no | github add-on |
| analysis (sonar) | no | sonar add-on |
| MCP servers | yes, through `mcp.call` | yes |

Both front-ends build the same SM from the same config, rules and hooks; `rex rt` stops using
`PermissionRules(None)` and stops importing `runtime.repl_helpers` (R).

## 7. Migration steps (each small, each with its test)

| # | Step | Test that proves it |
|---|---|---|
| 1 | `Action` record + typed subjects + `SM.check` as a facade over today's `PermissionRules` | verdict-equality test: old vs new verdicts identical on the existing permission suite |
| 2 | Typed vcs subjects: commit message is no longer part of the subject; one git read-op list (R: `git.py:207` vs `rules.py:94`) | `deny vcs.push` does not deny a commit whose message contains "push"; both lists gone, one remains |
| 3 | `vcs.push` and `vcs.sync` decided in the SM, in local and guard mode (R: regex at `bash.py:434,:586`, skipped in guard) | push, fetch, pull, remote add are denied in both modes by default |
| 4 | `rex rt` builds the SM from user rules and hooks; webfetch redirect check (R: `rt/parts.py:63,71`) | a user deny rule and a hook block in `rex rt`; a redirect to a denied host is refused |
| 14 (DONE 2026-12-05 for the ask rule; `bash_parse.py` split into three files, NOT cut; `core/tools/bash.py` still 602 lines) | bash as last resort: always ask, no allow patterns, deny without asker; `bash_parse.py` cut to claim check + display, `bash.py` under 500 lines | allow rule for `shell.exec` is rejected at load; non-interactive bash denied; line-count test |
| 5 | `/tool` goes through the SM (R: `runtime/commands.py:77-103`) | `/tool` of a denied action is refused |
| 6 | Default DENY: unknown tool, unknown kind, undeclared action = deny; `mcp.trust_readonly` adds no allow | unknown tool denied; MCP read-only claim yields ask, not allow |
| 7 | One rule store, one "always" memory, one outward notion; legacy role table folded into profiles | duplicates removed; grep test finds one definition each |
| 8 | Profiles as action sets, frozen at start, in the session record | action outside the profile denied; profile change mid-session refused |
| 9 | Capability registry + manifest loader + detection + `rex doctor` (merges P stage 1); one wiring site for tools, exec seam given by the session (R: 4 wiring sites) | fake backends detected or not by PATH; `rex doctor` table; all front-ends get the same tool set |
| 10 | Logging base service: `[logging]` TOML -> stdlib `dictConfig`, named loggers with inherited levels, `REX_LOG` override, redaction filter, separate always-on audit streams `audit.sm` and `audit.identity`, add-on `logger` key in manifests, optional JSON-lines appender with the fixed event schema and correlation ids | planted secret never reaches any appender; SM verdict and add-on run share `action_id`; every JSON line validates against the schema field list; `rex.addon.mail=debug` shows imap debug but not `rex.sm` debug; audit lines written with root at `error`; tool output truncated at debug |
| 11 | `identity` base capability: `whoami`, `list`, `use(service)`; backends Windows Credential Manager, Secret Service/libsecret (or keyring file), macOS Keychain, 0600 file fallback; manifests declare `identities`, profiles list them | a fake secret reaches the declaring add-on and never appears in tool results, transcript or log; undeclared or unlisted identity denied; each use logged as service, add-on, time |
| 12 | `compiler` and `build` interfaces with javac and mvn add-ons; `claims` | `compiler.run` works through javac; `shell.exec "mvn test"` is denied with "use build.test" |
| 13 | `vcs` add-on (git) owns all git ops; git handling removed from `bash.py` | git through bash denied; vcs actions pass the step 2-3 tests |
| 15 | Remaining backends: gcc, clang, rustc, gradle, cargo, make; `rex rt` free of `runtime.*` imports | contract suite per add-on; import-lint test |
| 16 | `mail` interface with stdlib `imap`, `pop3`, `smtp` backends (`mail.get`, `mail.draft`, `mail.send`) | test servers on loopback; a non-TLS remote host is refused; credentials only through `identity` |
| 17 | `rex cli` provider add-ons: github, sonar, mail `outlook`, `gmail`, `msgraph` (level 1, outside the rex repo per P) | contract suite; absent in `rex rt` by default |

**Order change (2026-12-04, after three review rounds on step 3):** step 14 moves right after step 4 and is done next. Every round found new holes in the bash text scanner (aliases, env names, interpreters, stdin shells), and each fix invites the next; the structural fix is that bash never auto-allows in guard mode (always asks, no allow patterns, denied without an asker). The numbers stay as they are so that existing references (step 13 removes the bash.py git regex) still hold. Steps 5-13 follow in their order.  

**Step 14 status (2026-12-05):** done in two commits. Bash never auto-allows (`SecurityManager(bash_asks=True)`, denied without an asker), `bash` allow rules are dropped at load, role profiles (kurt, elsa) are exempt through `permissions.profile_bash_allow` until step 12. The scanner was split instead of cut: the deny side (git remote ops, deny/ask rules) still needs the full word scanner, so `bash_parse.py` keeps scan + deny subjects, `bash_words.py` has wrapper stripping and inner commands, `bash_allow.py` the profile-only whitelist; every file is under 500 lines. The shell tool `core/tools/bash.py` (602 lines) is not split here (its tests patch module names; step 13 removes the git-push regex); the real cut to claim check + display comes with the typed actions of step 12.

Steps 1-8 fix the review findings without new features; 9-17 add the registry, logging and identity (before any add-on that needs a credential) and backends. Each step is one commit and one
agent run; the existing permission tests stay green after every step.

## 8. What the orchestrator application must mirror

The private orchestrator application on Claude Code has the same two levels, so it mirrors this design:
- **Same action catalogue names and kinds**, so a plugin's "actions it needs" list means the same on both engines.
- **Its guard hook is its SM:** it maps Claude Code tool calls (Bash, Read, Write, Edit, WebFetch, MCP) to `Action`
  records and applies deny > ask > allow > default deny, frozen per session.
- **Level 1 there = its tools** (git, issue tracker, analysis, mail) as capability add-ons with the same manifest
  shape; **level 2 = its plugins** (orchestration, tracker, librarian, writing), which request and never grant.
- **Bash is last resort there too:** claimed binaries (git push, mvn, javac) through Bash are denied with a hint to
  the capability tool; no allow patterns for Bash.
- **Identity as the one credential source:** its tools get secrets only through the same `identity` interface,
  never as model-visible values; every use logged without the value.
- **Profiles per agent role** as action sets; a sub-agent never wider than its parent; push/send opt-in only.
- A shared contract test (catalogue + verdict table) runs in both repositories so they cannot drift.

## 9. Known limits of the text scanner

The bash check (steps 1-4) reads command text. It denies remote or unknown git by allow-list, git environment
variables that start another program, and never auto-allows an opaque command word, a script file or a shell fed
from stdin. It cannot close these, because they need the program's own behaviour, not its text:

1. **Write, then run (c).** A tool writes a file that a later local git command executes. `.git/**`, `.gitmodules`,
   `.gitattributes` and the `core.hooksPath` folder are denied for `fs.write` / `fs.edit` in guard mode (
   `git_paths.py`); other files a program may later run are not covered.
2. **Interpreters with git inside (d).** `python -c`, `perl -e`, `awk 'BEGIN{system(...)}'`, `vim`, `less` and
   similar can start git (or anything) from inside; their code is not parsed.

Real defences: the guard container has the network off and no host credentials; design step 14 made `shell.exec`
always ask (no allow patterns, deny without an asker; hooks may only tighten it; only role profiles, through a
profile-only switch, keep exact allow-listed commands). The scanner is still a guard rail against accidents, not
a security boundary: it decides deny and ask rules, never an auto-allow, except the exact allow-lists of role profiles.

3. **Exact commands still run repo code and config.** An allow-listed `mvn test` loads `pom.xml` plugins, `pytest`
   loads `conftest.py` and `pytest.ini` addopts, `git status` honours `.git/config` `core.fsmonitor` and
   `.gitattributes` textconv. Role profiles cannot write files, so exploiting this needs an already hostile repository.
