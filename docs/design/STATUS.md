# rex design status

This file tracks every stage of the 2026-11-30 plans and the open review items. Update it after each agent hand-back.
"Released" means included in a published rex version. Dates are 2026-MM-DD; "-" means not yet.

Plans: [tools and plugins](2026-11-30-tools-and-plugins-plan.md) (P), [sub-agents](2026-11-30-subagents-plan.md) (S).

| item | plan doc + section | designed | built | reviewed | released | commit/notes |
|---|---|---|---|---|---|---|
| Tool loader + built-in manifests + security manager | P section 7, stage 1 | 2026-11-30 | - | - | - | - |
| `kb` search package | P section 7, stage 2 (section 3) | 2026-11-30 | - | - | - | - |
| Seams, lock, trust | P section 7, stage 3 | 2026-11-30 | - | - | - | - |
| `rex tool serve` (MCP) | P section 7, stage 4 | 2026-11-30 | - | - | - | - |
| Further tool packages (github, sonar, pdf, kb Solr) | P section 7, stage 5 | 2026-11-30 | - | - | - | - |
| Controller channel for the orchestrator | P section 7, stage 6 | 2026-11-30 | - | - | - | needs S steps 1-4 and 6 |
| Sub-agents 1: roles, spec, narrowing | S section 7, step 1 | 2026-11-30 | - | - | - | - |
| Sub-agents 2: child runner in-process | S section 7, step 2 | 2026-11-30 | - | - | - | - |
| Sub-agents 3: process + channel | S section 7, step 3 | 2026-11-30 | - | - | - | - |
| Sub-agents 4: manager + `task` tool, foreground | S section 7, step 4 | 2026-11-30 | - | - | - | - |
| Sub-agents 5: rex rt UX | S section 7, step 5 | 2026-11-30 | - | - | - | - |
| Sub-agents 6: background, parallel, resume | S section 7, step 6 | 2026-11-30 | - | - | - | - |
| Sub-agents 7: guard mode | S section 7, step 7 | 2026-11-30 | - | - | - | - |
| Sub-agents 8: recipes | S section 7, step 8 | 2026-11-30 | - | - | - | - |
| Packaging: one installer per mode | P section 7a (after stage 1, before v1) | 2026-11-30 | - | - | - | runtime / tui / ui / web + add-on tool packages |
| Packaging: PyPI packages + indexes (public pypi.org, private internal; visibility check in publish) | P section 8, items 2-3 | 2026-11-30 | - | - | - | - |
| `rex install` / `rex uninstall` (stdlib, no pip) | P section 8, item 2 | 2026-11-30 | - | - | - | - |
| Installer bug: `py_vision_free` not shipped, `rex cli` fails | P section 8, item 5 | 2026-11-30 | - | - | - | fix before next release |
| Fast start (one process, lazy imports, `.pyc`, embedded Python) | P section 8, item 6 | later | - | - | - | after v1 |
| Examples (embedded chat/librarian, devops/tester) | P section 8, item 7 | later | - | - | - | once rex is stable |
| Guard .git read-only + host check (mount mode) | open item (guard) | - | 2026-11-30 | REMOVED 2026-12-01 | - | commits 042eacc..aa55427; replaced by copy mode below |
| Guard copy mode phase 1 | [guard copy mode](2026-12-01-guard-copy-mode.md) | 2026-12-01 | 2026-12-01 | live podman a-e passed | - | commit 46bb34c |
| Guard copy mode phase 2: mount mode removed (gitprotect, gitwatch, guard git RPCs gone), manifest in a state volume, held/conflict clean-up, `/sync` in the banner, SandboxManager mounts refused, docs rewritten | same, section 9b | 2026-12-01 | 2026-12-01 | live podman a-e, g, h passed (27/27); independent review pending | - | commit 9160f76 |
| `rex rt`: a multi-line paste is one prompt | owner bug 2026-12-01 | 2026-12-01 | 2026-12-01 | simulated Windows Terminal and IntelliJ; real terminals not tried | - | `rexlib/rexlib/cli/paste.py` |
| `rex cli` (TUI) hidden for 0.4.0 | owner decision 2026-12-01 | 2026-12-01 | 2026-12-01 | - | - | prints "not available"; code kept |
| Version 0.4.0 | - | 2026-12-01 | 2026-12-01 | - | - | `ai_runtime_rex.__version__`, CHANGELOG.md |
| regex/alias/grep LOW fixes | open item (review findings) | - | 2026-11-30 | - | - | commits caf0e39, 8ca2384, 541beaf |
| rex cluster edition v2.1 (read-only diagnosis, hashed plan, deterministic executor, TLS, stage 0 probe), stages 0-4 | [cluster edition](2026-12-02-cluster-edition.md) | 2026-12-02 | - | - | - | Opus review fixes applied; 3 open scope questions |
| lib-rex: `lib_runtime_rex` facade, `Config`/`Runtime`/`run`, role profiles, dist `lib-runtime-rex` | [lib-rex](2026-12-04-lib-rex.md) | 2026-12-04 | 2026-12-04 (steps 2-5) | - | - | workflow not run; steps 6-9 open |
| Security manager + capabilities: typed actions, default deny, profiles as action sets, capability registry with add-on manifests, bash last resort | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md) | 2026-12-04 | - | - | - | 17 migration steps (transport-neutral mail, logging base service and identity base capability added same day); merges P stage 1 at step 9 |
| SM step 1: `Action` record, typed subjects, `SecurityManager.check` facade | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | 91df1ae: verdict-equality test (20 calls x 3 modes); the gate uses the facade |
| SM step 2: typed git subject (op, branch, files), one git read-op list (`tools.git.READ_OPS`) | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | 71b9feb: `branch` now reads without asking; `show` gone; golden file updated |
| SM step 3: `vcs.push` / `vcs.sync` decided in the SM, every mode | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | 4f97f2a: bash.py regex kept as a backstop (removed at step 13) |
| SM step 4: `rex rt` prompt builds its gate from user rules and hooks, webfetch redirect check | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | commit `SM step 4`: post_tool hooks are not wired in the prompt; verified by tests/test_rt_gate.py |
| SM steps 1-4 review fixes (Opus): step 3 by allow-list (local git set; push/sync/other denied per part; opaque command word or script never allowed; opt-in = allow rule naming the op; padded commands denied), old-vs-new verdict corpus test, rex_gate copies the config | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | local bash tool still refuses `git push` even with the opt-in (regex removed at step 13); `git(...)` rules stop matching commit messages (CHANGELOG) |
| SM step 3 re-check fixes: git env vectors denied (allow-list of names), stdin shells never allowed, opt-in only for literal parts, `.gitattributes` protected, SM doc section 9 known limits | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), sections 7, 9 | 2026-12-04 | 2026-12-04 | - | - | scanner limits (write-then-run, interpreters) documented, not closed |
| SM round-3 fixes: HOME/XDG, names set without `NAME=`, interpreter + script opaque; design: step 14 (bash always asks) moved right after step 4 | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-04 | - | - | next: step 14, not started |
| SM step 14 (ask rule done; scanner split not cut; `bash.py` >500; audit fixes: hook allow, profile switch, rt outward, kurt/elsa exact lists): bash always asks in every mode, bash allow rules rejected at load (the gate is the only entry, so no other Config user exists), role profiles exempt, bash scanner split into `bash_parse` / `bash_words` / `bash_allow` (all under 500 lines, ALLOWED entries removed) | [SM and capabilities](2026-12-04-security-manager-and-capabilities.md), section 7 | 2026-12-04 | 2026-12-05 | - | - | `core/tools/bash.py` (shell tool, 602 lines) not split: its tests patch module names; the git-push regex goes at step 13. Kurt/elsa still allow-list bash until step 12 typed capability actions |
| rex web S0: branch `feat/web`, baseline | [rex web](2026-12-12-rex-web.md), section 7 | 2026-12-12 | 2026-12-12 | - | - | full pytest on Windows (Python 3.14.7, worktree with the public kikolib / py-vision-free wheel caches copied in): 4622 passed, 30 skipped, 1 failed = `test_private_names` on the design doc itself (2 private product names in `2026-12-12-rex-web.md`, see S0 note F-PN); `--jsonl` ready/bye smoke (F1) green |
| rex issue F2: `ai-rex` refuses to start without a key even for a loopback endpoint (`ValueError: liteLLM.api_key is not set`) | [rex web](2026-12-12-rex-web.md), F2 + D5 | 2026-12-12 | - | - | - | OPEN, not built in rex web; the web server works around it (loopback-only placeholder key, D5) |
| rex web F-PN: the rex web design names two private sibling products; `tests/test_private_names.py` fails on it, and S3/S5 would bring those names into code | [rex web](2026-12-12-rex-web.md), sections 1-3 | 2026-12-12 | - | - | - | FIXED 2026-12-12: neutral names (WebUI, WebDesk) in the design; no exemption; moved code uses `web` / `rex web` only |
| rex web S1: bridge G1 (`permission` + `remember` / `remember_folder` / `detail_format`; `allow_always_folder` reaches the gate) + G3 (`tool_end` + `name` / `ms` / `preview` <= 2000 / `diff`) | [rex web](2026-12-12-rex-web.md), section 3 | 2026-12-12 | 2026-12-12 | - | - | tests/test_jsonl_bridge_web.py. R8: `--jsonl` attaches NO allow buffer by default (protocol mode is not env-only), so no folder answer is offered and "Always" becomes an exact allow rule kept in the workspace store (persist on); `--allow-buffer N` works with `--jsonl` (live-checked) -> S3: the web child passes `--allow-buffer 1024` |
| rex web S2: bridge G2, sessions over the wire (`--jsonl --session ID` / `--continue`; `ready.session`, `history` on resume, save after every chat, `reset_ok.session`, command `sessions`) | [rex web](2026-12-12-rex-web.md), section 3 | 2026-12-12 | 2026-12-12 | - | - | new `core/cli/jsonl_sessions.py`; `open_session` / `save_session` moved from `runtime/oneshot.py` to `core/session`; tests/test_jsonl_sessions.py. `--continue` with no earlier session creates an (empty) session file at start; empty sessions are hidden from `sessions` but stay on disk. `--help` still says "One-shot" for both flags (help snapshot test kept; fix with S9 docs) |
