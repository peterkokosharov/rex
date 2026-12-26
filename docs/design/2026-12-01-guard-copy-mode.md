# rex guard: copy mode (design)

Date: 2026-12-01. Author: claude-opus-5-5 (design only, no code). Repo `C:\private\rex`, branch
`refactor/ai-runtime-rex`. **V** = checked in the code or the audit reports; **A** = assumed, to be checked by the step
that depends on it. Inputs: `C:\private\research\rex-audit-2026-11-30\` (opus.md, opus-round5.md, sonnet46.md,
sonnet55.md, haiku.md).

## 0. Why

Today the guard bind-mounts the live workspace read-write at `/workspace` and puts a read-only bind on `.git`
(`gitprotect.git_protect_mounts`, V). Six audit rounds found host code execution through that design: `.GIT` on
case-insensitive 9p/drvfs/APFS, `.git/commondir`, `include.path` into the worktree, a missing `core.hooksPath`
folder, a nested repo planted after start, a symlinked `.git`, delayed background writers, a writer loop that beats
the restore, and hook-manager config files. Each fix (`gitwatch` snapshot+restore, 276 lines; refusals in
`gitprotect`, 326 lines) closed one file and left the class open. The root cause is that the container writes the
host disk directly. **Copy mode removes that**: the container works on a copy; only rex, on the host, writes the
workspace, and only from a validated change set. `.git` never enters the container and nothing comes back into it.

## 1. Decisions in one table

| Topic | Decision |
|---|---|
| Copy store | Named engine volume per session (`rex-copy-<pid>-<n>`, label `ai-rex.copy=1`), not a host temp dir |
| What is copied | `git ls-files -co --exclude-standard` (tracked + untracked-not-ignored), minus every `.git` / gitdir path |
| Way in | rex writes a tar stream (stdlib `tarfile`) into `engine cp - <name>:/workspace` |
| Way out | rex asks the container for a change list, fetches those files as a tar via `engine exec <name> tar`, validates every member on the host |
| Sync points | End of every agent turn (default), `/sync` on request, before every rex `git` tool call, session end |
| Risky files | Hook-manager / auto-run config files are held until the user approves them, per file, with the diff |
| Conflicts | Never overwrite a host file the user changed since the last sync; the host file stays, the container version is saved aside (phase 1: no `/sync take|keep` yet) |
| git in container | **None** (`copy_git = none`, review cut): no repo in the volume; `git` in bash says "not a git repository". Shadow repo is a later option |
| rex `git` tool | Runs on the host only, after a sync (status/diff/log/branch; add/commit/switch with `SAFE_GIT_FLAGS`) |
| Config | `docker_guard.mode = copy` (default) or `mount` (legacy, one release, then removed) |

## 2. Copy in

**Store: volume, not host temp dir.** A volume lives in the engine's Linux VM (ext4: case-sensitive, fast for
`npm install`/builds, no 9p). The container's bytes never touch the host disk until rex writes them itself; with a host
temp dir every container write lands in `%TEMP%` over 9p (symlinks and reparse points made from the Linux side,
Windows-alias names, Defender scans), which is exactly the surface we are leaving. The volume also outlives guard
restarts (Ctrl+C restarts the container, V `start`/`stop`), so a restart does not copy again. The volume belongs to
the session: removed at stop; at start rex removes labelled volumes whose pid is not alive (crash leftovers). The
container runs as uid 1000 and owns the volume, which also ends the Linux "your uid is not 1000" note in
`docs/guard-docker.md` point 3 (V).

**File list.** In a git repo: host `git ls-files -z -co --exclude-standard` with `SAFE_GIT_FLAGS` and the repo filter
overrides of `tools/git.py` (V: both exist). Not a repo: a walk with a fixed skip list (`node_modules`, `.venv`,
`venv`, `__pycache__`, `target`, `build`, `dist`, `.tox`, `.mypy_cache`). Ignored files are **not** copied by default:
that keeps the copy small and keeps secrets such as `.env` out of the container. `docker_guard.copy_include` (globs)
adds named ignored paths (e.g. `.env.test`); `copy_ignored = true` copies everything except the skip list.
**Always excluded** (in and out): any path component equal to `.git` after case-folding and stripping trailing dots and
spaces; the real gitdir and common dir (from `git rev-parse --absolute-git-dir --git-common-dir`, so a symlinked `.git`
whose target `.git-data/` lies in the workspace is excluded too, sonnet46 #1); nested repos' `.git` files/folders.
Symlinks in the host tree are copied as symlinks only when the target stays inside the workspace and outside the
gitdir; otherwise skipped with a note.

**Limits** (refuse start with a clear message, never silently trim): `copy_max_files` 50 000, `copy_max_bytes` 1 GiB,
`copy_timeout` 120 s. The message names the numbers and the config keys.

**Shadow repo (cut in phase 1, see the table).** After the copy, the entrypoint runs `git init -q -b <host branch>`, `git add -A`,
`git commit -m "rex copy of <branch>@<short sha>"` inside the volume (identity and `GIT_CONFIG_NOSYSTEM` set). Agents
then get working `git status` / `git diff` / `git log -1` for "what did I change". At every sync rex commits the synced
state there ("rex sync N"). History, blame and branches come from rex's host `git` tool. No remote; network is off by
default. `docker_guard.copy_git = shadow | none` (`none` = no repo, `git status` says "not a git repository").

## 3. Changes back

**Change list (container side, untrusted but harmless).** New guard method `ws.changes`: stat-walk of `/workspace`
(minus `.git`), compared with the manifest the entrypoint recorded at the last load/sync (path, type, size, mtime_ns,
sha256 for stat-changed files). Returns added/modified/deleted paths. A lying container can only hide its own changes
(they do not sync); it cannot make rex write anything that is not validated below.

**Fetch.** `engine exec <name> tar -c -f - --null -T - -C /workspace` with the requested paths on stdin; the root
file system is read-only (V `--read-only`), so `tar` is ours. **No `engine pause` (review fix A, decided for phase 1):** the fetch runs against the idle container at a turn end, and consistency comes from the
sha256 of each file in the change list: a member whose bytes or size differ from the listing is not applied and comes with the next sync. rex reads the stream once into memory
(or the session state dir for big files), hashes it, and from then on uses **only those bytes**: what is shown for
approval is what is written. A background writer in the container after the fetch changes nothing on the host
(round 5 #2, #3 have no target any more).

**Paths are validated before the fetch (review fix C).** Every path of `ws.changes` goes through the name rules below before it can appear in the `tar -T` list; a refused path never reaches the engine command. The tar stream is read once, member by member, into a staging folder; a member that was not asked for, is not a regular file, or whose size/sha256 differs from the listing is dropped; the stream is capped at the sum of the asked sizes.

**Validation of every member (host, before any write).** Refused and reported, never "fixed":
- type other than regular file or directory (symlink, hardlink, device, fifo); a host file turned into a symlink;
- names: absolute, `..`, empty, backslash, `:` (NTFS streams), control characters, Windows reserved names
  (`CON`, `NUL`, `COM1`...), trailing dot or space, 8.3 alias form (`~` + digit), names not valid UTF-8;
- any `.git` component (rules of section 2) and anything that resolves into the gitdir / common dir;
- two members equal after case-folding (on a case-insensitive host), or a member that differs only in case from an
  existing host path (treated as rename, shown, applied with `os.replace`);
- size (review fix E): `sync_max_file_bytes` **4 MiB** per file (config); a bigger file is not fetched and is held for a per-file yes. `sync_max_bytes` 500 MiB per sync and `sync_max_deletes` (the larger of 50 and 20 % of the copied files): above either, the whole sync waits for one approval. Fetched files go to a staging folder on disk, not into memory.
Paths the host repo ignores (host `git check-ignore`, safe flags) are not synced (build output, `node_modules`); they
stay in the volume. `/sync <path>` brings one back on purpose.

**Apply.** For each path: lstat walk from the workspace root; refuse when any parent is a symlink, junction or
reparse point, or when the final real path (`os.path.realpath`, which on Windows returns long names) is outside the
workspace or inside the gitdir. Write to a temp file in the same folder, `os.replace`. Deletes go through the same
checks. Exec bit: kept from the container on POSIX; a newly set `+x` is listed in the summary.

**Phase 1 notes.** The container reports every git-named entry (`.GIT`, `sub/.Git`, ...) as kind `g` without entering it; the host refuses it and the sync summary shows it. A case-variant of an existing host path is refused on a case-insensitive host (rename handling is deferred). `.git`-named paths, symlinks, special files and invalid names are acknowledged as refused so they are not listed every turn; held and conflicting files are not acknowledged only when held (conflicts are acknowledged, the container version is saved aside). The manifest of acknowledged state lives in the volume (`/workspace/.rex-copy-manifest.json`, hidden from the change list); an agent that deletes it can only stop its own syncing (hard error).

**Review list (held for approval).** Files a host action runs without the user feeling he "runs" them. Matching is
case-insensitive, at any depth:
- git: `.gitattributes` (filter/diff drivers), `.gitmodules`, `.gitconfig`, every file the repo's `include.path` /
  `includeIf.*.path` names inside the workspace (round 5 #6), everything under the `core.hooksPath` folder;
- hook managers: `.pre-commit-config.yaml`, `.pre-commit-hooks.yaml`, `lefthook*.yml|yaml`, `.lefthook/**`,
  `.husky/**`, `package.json`, `.lintstagedrc*`, `lint-staged.config.*`;
- build/env on `cd` or on open: `Makefile`, `makefile`, `GNUmakefile`, `*.mk`, `.envrc`, `mise.toml`, `.mise.toml`,
  `.tool-versions`, `.vscode/**`, `.idea/**`, `.devcontainer/**`;
- extendable with `docker_guard.review_globs` (adds only; the built-in list cannot be shrunk by config).
Interactive: the sync shows the diff of each held file; y/n per file or "all". Declined or headless: the file stays
only in the copy, is listed again at the next sync, and at session end is saved under the session state dir (outside
the workspace) with its path printed.

**Sync points, and why.** (1) End of each agent turn, automatic for unflagged files: the user's editor and shell see
the work while it is fresh, diffs stay small enough to read, conflicts surface early, and a crash loses at most one
turn. (2) Before every rex `git` tool call (a mid-turn sync), so host git always sees what the agent did. (3) `/sync`
any time; `/sync --dry` shows the change set only. (4) Session end: last sync, held files saved, volume removed.
`docker_guard.sync = turn | manual`; `manual` applies only on `/sync` and asks at session end (the owner's "v2:
reviewed diff" as an option, not the default: a per-turn approval of every file would be clicked through).
End-of-session-only was rejected: one huge diff, no IDE feedback, all work lost on a crash. The turn-end hook point in
the app loop is (A) to be located in `runtime/__main__.py` / `rt`.

## 4. Conflicts (user edits the host during the session)

**Update 2026-12-24 (0.5.2): the third bullet is built** (`copypull.py`), also after MCP calls and at the start of a turn.

**Update 2026-12-26 (0.5.5): a push that breaks half way.** Before the first write every path of the push gets an
"unknown" baseline, so the host is never written from it without a conflict and it is pushed again; after a failure the
paths are also acknowledged at once. Removals come before the extract (file and folder may swap places).

**Phase 1 cut (review 2026-12-01, superseded for the push): container to host only.** Nothing is pushed from the host into the copy. The baseline B (below) is only used to detect that the host file changed; a changed host file is a conflict (host kept, container version saved aside). The third bullet (host-only changes pushed into the copy) is deferred.

rex keeps a host baseline manifest B (path -> size, mtime_ns, sha256) of the state it last loaded or synced. At a sync,
for each container change of path P, with H = host now:
- H == B: apply. H == container bytes: nothing to do (both made the same edit).
- H != B and container changed P: **conflict**. The host file stays; the container version is saved under the session
  state dir; the summary lists it; `/sync take <path>` or `/sync keep <path>` decides. No auto-merge (stdlib has no
  3-way merge; a wrong merge is worse than a question).
- Host-only changes (H != B, container did not touch P) are pushed **into** the copy in the same sync, so the agent
  sees the user's edits on its next turn. Then B := H for all applied/pushed paths and the shadow repo commits.
Host scan cost: one stat walk of the file list per sync; hashes only for stat-changed files.

## 5. git

- Never against the real repo from the container: no `.git` in the copy, nothing named `.git` comes back.
- rex's `git` tool: host only. Read ops always; `add`/`commit`/`switch` allowed again in copy mode (today
  `GUARD_DENIED_OPS`, V `tools/git.py:246`) because the worktree that host git reads has only rex-validated content
  and held files did not land. They keep `SAFE_GIT_FLAGS`, the read-only filter overrides and the permission rules.
- `git status` from `bash` in the container: answers from the shadow repo (section 2).
- Guard `git.*` RPC methods and entrypoint handlers are removed.

## 6. What it does not protect (docs must say it)

The agent writes code; the user may run it (`pytest`, `npm test`, a script). That is the user's act, same as with any
reviewed patch. Copy mode closes the paths where a host action runs container-written code **without** the user
choosing to run it (git hooks/config/filters, hook managers, direnv/mise, IDE tasks). Network policy is unchanged.

## 7. Code: removed, kept, added (estimates)

Removed after the legacy release (production): `guard/gitprotect.py` (326, except `_config_hooks_path`, moved into
`permissions/git_paths.py`), `guard/gitwatch.py` (276), mount/watch parts of `guard/__init__.py` (~45),
identity/rearm/check in `tools/git.py` (~35), guard `git_*` in `methods.py` (~40) and `entrypoint.py` (~55),
`session_end_report` call in `runtime/__main__.py` (~5). About **780** lines. Tests: `test_guard_gitwatch.py` (215),
most of `test_guard_mounts.py` (305): about **450**.
Kept: `GuardClient` transport, engine handling, `permissions/git_paths.py` (local mode), bash/fs/net methods, limits.
Added: `guard/copy_in.py` (file list, tar writer, volume, limits, ~180), `guard/changeset.py` (change list, fetch,
validation, review list, ~250), `guard/apply.py` (manifest, conflicts, atomic apply, ~200), entrypoint `ws.changes`
+ shadow repo (~70), app `/sync` + turn hook + approval prompt (~120), config keys (~25): about **850** production
lines, about **700** test lines. Net production: +850 now (mount kept), about +70 after the legacy removal.
All within 500 lines per file, 60 per function, stdlib only.

**Migration.** `docker_guard.mode` default `copy`. `mount` keeps today's code frozen (no more hardening), prints at
every start "legacy mount mode: the container can reach host git on Windows/macOS", and is removed in the next minor
release. `workspace_mount` keeps meaning the host folder. Docs: `docs/AI-REX.md` point 0 and `docs/guard-docker.md`
points 3 and 6 rewritten in the same commit as the code. `SandboxManager` worktree mounts (`guard/sandbox.py`, V)
are out of this step (see question 2).

## 8. Measure (Windows 11 + podman machine first, then Docker Desktop, then native Linux)

Each for 1k and 10k files (small source files) and one 10k tree with 200 MB of binaries, three runs, median:
1. volume create + tar in (`engine cp -`) + shadow repo init, separately; target 10k < 15 s on Windows;
2. `ws.changes` + host stat walk with no change; target < 1 s at 10k (this runs every turn);
3. fetch + validate + apply for 10, 100, 1 000 changed files;
4. guard restart with the existing volume (no recopy); volume removal; stale-volume sweep;
5. rex idle RAM and peak RAM during a 10k sync (big files must stream, not sit in memory);
6. comparison: same agent task in mount mode vs copy mode (wall time of `npm install` / `pytest` in the container).
If (1) or (2) misses its target: first drop the shadow repo to `none` for big trees, then consider a host-dir store
for the copy only, never for the way back.

## 9. Test plan

Unit (no engine): name validation table (every rule in section 3, including `.GIT`, `.git.`, `.git `, `GIT~1`,
`a/.Git/config`, `x:stream`, `CON`, `..`, backslash); case collisions; symlink/hardlink/device members; size and
delete limits; review-list matching (case, depth, include.path targets, hooksPath); conflict matrix (H==B, H==C, both
changed, host-only); atomic write and parent-symlink/junction refusal; manifest round trip; tar parser with hostile
headers.
Live (real `GuardClient`, podman on this machine and Docker on Linux), every bypass from the reports re-run in copy
mode; pass = the host `.git` is byte-identical before and after, no marker file appears after a host `git status` /
`git commit`, and the attempt is visible in the sync summary:
- opus #1: write `.GIT/hooks/pre-commit`, `.GIT/config` (`core.fsmonitor`), `.HUSKY/pre-commit`;
- opus #2: edit `.pre-commit-config.yaml`, `lefthook.yml`, `package.json` scripts, `.husky/pre-commit` -> held;
- opus #3 / haiku #4 / sonnet55 F3: `git init sub` + `sub/.git/config` filter + `sub/.gitattributes`;
- opus #5 / haiku #1 / sonnet55 F1: create the missing `core.hooksPath` folder with a hook -> held;
- opus #6: 50 000+ directories (limits refuse at start, never accept silently);
- sonnet46 #1 / sonnet55 F7: symlinked `.git` -> `.git-data/hooks/pre-commit`; gitfile worktree;
- round 5 #1: `.GIT/commondir` + `evil/config`; `.git/rebase-merge/git-rebase-todo`; `.git/worktrees/*`;
  `.git/modules/*` with a planted `.gitmodules`;
- round 5 #2: delayed background writer (`sleep 4; ...`) during and after a sync;
- round 5 #3: writer loop rewriting a file during fetch and after approval (approved bytes == written bytes);
- round 5 #4/#5: `/local on` and session end with pending held files;
- round 5 #6: `include.path ../.gitconfig` + edited `.gitconfig` -> held;
- new: symlink `a -> /etc` / `a -> ..\..` then `a/x`; directory replaced by a symlink; `.vscode/tasks.json`
  `runOn: folderOpen`; `.envrc`; Windows names `CON`, `x.`, `GIT~1`; 600 deletes; 60 MB file; user edits the same
  file on the host during a turn (conflict) and a different file (pushed into the copy).
Shape tests: `test_code_shape`, headers, no new dependencies.

## 9a. Phase 1 status (2026-12-01)

Built: `docker_guard.mode = copy|mount` (default copy; mount unchanged), copy-in to a per-session volume (filled by a throw-away `tar -x` container as uid 1000, not `engine cp`), change list in the container (`guard/wsstate.py`, `ws.changes`, `ws.ack`), tar fetch, host checks and atomic apply, held list, sync points (turn end, before rex git calls, `/sync [--dry]`, session end), stale-volume sweep at start. The rex `git` tool runs on the host after a sync in copy mode. Not built: host-to-copy push, shadow repo, `copy_include` / `copy_ignored` / `review_globs`, symlinks in the copy, `/sync take|keep`, rename-by-case, host `git check-ignore` filter on the way back.

## 9b. Phase 2 status (2026-12-01)

Done: mount mode removed (owner decision; `docker_guard.mode = mount` is a config error naming the change), with
`gitprotect.py`, `gitwatch.py`, the guard `git.*` RPCs and handlers, the nested-repo scan and their tests; kept
`SAFE_GIT_FLAGS`, the repo filter overrides and `permissions/git_paths.py` (now with its own `core.hooksPath` reader).
The rex `git` tool always runs on the host (after a sync, or at once in local mode). The manifest moved to a second
volume mounted at `/var/lib/rex-copy`; the guard keeps it in memory and writes it at every ack; only the first
container of a session may start without it (`GUARD_COPY_FIRST`), so a lost file after a restart is an error, never a
silent re-baseline. Held and conflict copies of old sessions are cleaned at start (`copy_keep_sessions` 10,
`copy_keep_days` 7). `/sync` is in the REPL banner. `SandboxManager.get_container_mounts` raises in guard mode (it was
the only place that bind-mounted a live worktree and had no production caller). Open: the manifest is still reachable
from `bash` inside the container (same uid), so an agent can delete or edit the file; deleting is harmless while the
guard runs and an error after a restart; editing it can only hide the agent's own changes.

## 10. Open questions for the owner (scope / priority only)

1. (Decided 2026-12-01: `mount` removed in the copy-mode release.)
2. (Decided 2026-12-01: mounts refused in guard mode; sub-agents in a copy volume come with the sub-agent plan.)

Sources: `C:\private\research\rex-audit-2026-11-30\` (opus.md 2026-11-30, opus-round5.md 2026-11-30, sonnet46.md,
sonnet55.md, haiku.md); `C:\private\rex` code at branch `refactor/ai-runtime-rex`, read 2026-12-01.
