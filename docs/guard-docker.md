# Run the guard in Docker on Linux

rex itself runs on the host; only the tool-execution guard runs in a container (`guard/entrypoint.py`, image
`ai-rex-guard:latest`). Tested layout: stock Linux (Linux Mint, Docker CE).

## How the guard works: copy mode (the only mode)

The container never sees your folder. At start rex copies the workspace (`git ls-files -co --exclude-standard`: tracked
files and untracked files that are not ignored; without git, a walk that skips `node_modules`, `.venv`, `build`, ...)
into a private engine volume `rex-copy-<pid>-<n>` and mounts only that at `/workspace`. `.git` is never copied.
A second volume `rex-copy-<pid>-<n>-state` holds the sync manifest at `/var/lib/rex-copy`, outside `/workspace`.
`docker_guard.mode = mount` (the old bind mount) was removed in 0.4.0: it is a config error that names the change.

**Sync points.** Around each agent turn, before every MCP call (0.5.3: the server runs on the host and must see the
agent's files; 0.5.5: before the `pre_tool` hook of an MCP or `git` call too, so the hook judges the same files) and after one that is not read-only (`docker_guard.sync = turn`, default;
`manual` = only on request), before every
rex `git` call, on `/sync` (`/sync --dry` lists the change set and writes nothing; `/sync` is also in the REPL banner
and `/help`), and at the end of the session. At a sync rex asks the container for a change list, fetches those files
as a tar, and checks every member on the host before it writes anything: no `.git` spelling (`.GIT`, `.git.`,
`GIT~1`), no symlink or special file, no absolute or `..` path, no Windows reserved name or `:`, no path through a
symlink or junction, nothing that escapes the workspace. Only regular files that pass are written (atomically).

**Held files.** A file that a host action would run without you "running" it is held until you say yes, per file, with
a diff, in a terminal: `.pre-commit-config.yaml`, `.husky/**`, `lefthook*`, `package.json`, `Makefile`, `*.mk`,
`.envrc`, `.gitattributes`, `.gitmodules`, the `core.hooksPath` folder, `.vscode/**`, `.idea/**`, `.devcontainer/**`,
and any file above `docker_guard.sync_max_file_bytes` (4 MiB). With no terminal (one-shot, bridge) nothing is
approved. A held file stays only in the copy and is listed again at the next sync; the bytes of a file held for its
name are also saved under `<state>/copy-sessions/<pid>/held/` and the path is printed (a big file or a bulk change is
saved there by the sync at the end of the session). A big file has no listed hash: only its size is checked against the
listing (0.5.5; before that it never left the copy). A sync of more than `sync_max_bytes` (500 MiB) or more
than `max(sync_max_deletes, 20 %)` deletions waits for one yes as a whole.

**The end of a session** (0.5.5). The last sync has no next one. What it does not apply (a big or bulk change nobody
approved, a read-only change) is saved under `held/`; deletions are listed in `held/DELETIONS-NOT-APPLIED.txt`. While
anything is neither on the host nor saved (no space, the sync failed or timed out, Ctrl+C, a file that changed while it
was fetched) the volume is **kept**: rex prints its name and the command that copies the files out, names it again at the
next start, and the start-up sweep leaves it (the mark is `copy-sessions/kept/<volume>` under the state folder; a rex
with another state folder does not see the mark and **will remove the volume**). The mark is never removed by rex, so the
note repeats until you remove the volume and delete the mark file. More than `sync_max_bytes` is not saved under `held/`:
it stays in the volume. What a background process writes after the last change list is lost. Run the printed command in cmd or a POSIX shell (Windows PowerShell 5 damages
binary output). It writes the `.tar` into the state folder, not the project. When done:
`docker|podman volume rm rex-copy-<pid>-<n> rex-copy-<pid>-<n>-state`, then delete the mark. Not covered: a file
refused for its name or kind, and a session killed before its end (its volume is swept at the next start, as before).
A file the guard cannot read (`chmod 000`) is left out of the change list and nobody is told (to fix in 0.5.6).

**Read-only paths** (0.5.4). `docker_guard.read_only: ["core/hooks", "Makefile.local"]` lists files and folders of the
workspace whose changes never reach the host, whatever changed them (a tool, a script) and without a question. The agent can
still change its own copy; each refused file is listed at the sync, and counted
at every later one for as long as the copy differs from the host (0.5.5); meanwhile host changes to that file do not
reach the copy.
`read_only_except` names exact files inside such a folder that may change; a new file there stays refused. A wrong entry (absolute, `..`) is a config error. An entry is a plain path that
exists, not a pattern: `core/hooks/**`, `*.mk` or a path that is not there would protect nothing, so the copy does not
start (0.5.5). One guard serves the whole process; an agent (or library caller) whose `docker_guard` section asks for more than the
running guard has (`read_only`, `engine`, network off, `allowed_domains`) gets an error (0.5.5). This
covers the sync (and, 0.5.5, `render_diagram`, which writes the host itself): the typed `git` tool and MCP servers
run on the host. Without a
container engine rex does not fall back to local tools while `read_only` is set: it is a usage error (0.5.5); with
`--local-tools` or `/local on`, your own choice, it warns that the list is not enforced.

**Conflicts.** A host file you changed since the last sync is never overwritten: the host file stays, the container
version is saved under `<state>/copy-sessions/<pid>/conflicts/` and listed. (No `/sync take|keep` yet: copy it by hand.)

A change that cannot be written now (the file is held by another program) is not acknowledged and is tried again at the
next sync, on Windows after a few short waits (0.5.5; about 1 s per sync over all files, none for a file marked
read-only). The sync at the end of the session has no next one: what it cannot write is saved under `conflicts/` and
listed as NOT written. A saved copy never replaces another one: a taken name gets `~2`, `~3`, ...

Before a host file is overwritten or deleted its content is compared, not only size and time (0.5.5). Looking for host
changes to take into the copy compares size and time only: a change that keeps both is not taken in.

**Host changes** (0.5.2). At the same sync points, files you or another program changed, added or deleted only on the host
are taken into the copy, by the same rules as at the start, and listed. A file the container changed is not touched.
After a conflict the next sync takes the kept host file into the copy. An
edit that has no place any more (the host turned its folder into a file, or the file into a folder) is refused and saved
under `conflicts/` too (0.5.5). The change list is read once more right before anything is removed from the copy; a
write after that reading can still be lost until the push into the copy has ended, the start of its containers
included (seconds with a real engine).
Not tried with a real engine: a folder that git does not track, renamed only in letter case on Windows. A failure is a note and is tried again; what a
broken push left in the copy is never written to the host (0.5.5).

**Clean-up.** The saved held and conflict copies of other, finished sessions are removed at the next start when older
than `copy_keep_days` (7) or not among the newest `copy_keep_sessions` (10). Volumes of crashed sessions (a pid that
is gone) are removed at start; the session's own volumes at its end.

**Limits** (the start refuses, it never trims silently): `copy_max_files` 50000, `copy_max_bytes` 1 GiB,
`copy_timeout` 120 s.

**Timings** (Windows 11, podman machine, measured 2026-12-01 on small trees of 1 to 3 files): copy in plus first
container start 4 to 5 s (the copy itself 2 to 3 s, mostly engine start-up), a sync with no change 0.01 s, a sync that
lands 5 changed files 0.6 s. Each sync also looks for host changes, and that grows with the tree: on 5000 files on
Windows 11 (git repository, nothing changed, measured 2026-12-26) about 0.5 s in rex, without the engine calls (2 to
3 s in 0.5.4). Trees of 10k files were not measured; the design's targets are 15 s and 1 s.

**git.** There is no repository in the container: `git status` there says "not a git repository". rex's own `git`
tool runs on the host, after a sync, with the checked command lines (`add`, `commit`, `switch` included).

**What is NOT protected.**

- **Network.** With `docker_guard.network: true` (or a `network_mode` other than `none`) the container can send
  anything it holds, including the copy of your source, to any host (`curl`, a script). `GUARD_ALLOWED_DOMAINS` limits
  `net.fetch` only, not `bash`. Network off is the protection against exfiltration.
- **Secrets in the copy.** Ignored files are not copied, so `.env` stays out only when it is in `.gitignore`. A
  tracked or untracked-not-ignored `.env`, key or token file is copied and readable by the agent, also when it appears
  during the session.
- **MCP servers.** They run on the host, outside the container. An MCP test runner (or a build or lint tool) **executes
  agent-written code on your machine**, with your rights; `docker_guard.read_only` does not cover what it writes. A failed
  sync before an MCP call is only a note on stderr: **the call still runs**, on the files the host has then.
- **Code you run yourself.** The agent writes code; running `pytest`, `npm test` or a script on the host is your act.
  Copy mode closes the paths where a host action runs container-written code without your choosing (git hooks and
  filters, hook managers, `.envrc`, IDE tasks), through the held list.
- **Approval fatigue.** Every held file asks; answering "all" without reading defeats the list. Read the diff.
- **Symlinks are skipped** in both directions (a symlink in the copy never reaches the host; one on the host is not copied).
- **Rename by letter case** (`a.txt` to `A.txt`) on a case-insensitive host is refused, not applied.
- Host to container: a command still running in the container that writes a file in the moment the sync refreshes it can
  lose that write. There is no shadow git repository in the container.
- A tool that bypasses the guard (`--local-tools`, `/local on`) works on the host directly: no copy, no checks.
- Podman: tested on Windows with a podman machine; rootless Linux podman is untested.

1. Build the image from the repository root:

   ```bash
   docker build -t ai-rex-guard:latest .
   ```

   The tag must match `docker_guard.image` in the rex config (default `ai-rex-guard:latest`).
   `docker compose build guard` builds the same image.
   If only an older tag exists (`rex-guard:latest`, or `runtime/guard:latest` from early checkouts), ai-rex uses
   it and prints one line asking for the rebuild; `install.sh` reports which image it found.

2. Your user must be allowed to talk to Docker: `sudo usermod -aG docker "$USER"`, then log out and in (or `newgrp docker`).
   Without it rex shows "permission denied while trying to connect to the docker API".

3. uid: the container runs as uid/gid 1000 (`guarduser`) and owns its two volumes; no host folder is mounted, so
   your own uid does not matter.

4. Network: `none` by default (`docker_guard.network_mode`). `docker_guard.network: true` drops the `--network` flag
   so the container gets the engine's default networking. `GUARD_ALLOWED_DOMAINS` is only a policy inside the
   guard and limits `net.fetch` only, NOT `bash`: with the network on, `curl`, `wget` or a script in the container reach any host. It needs a network mode other than `none` to have any effect. `docker_guard.network` takes true/false/yes/no/on/off/1/0; any other word is a config error. A configured engine that is not installed stops ai-rex with an error; it never falls back to local tools by itself.

   Engine: `docker_guard.engine` is `docker` (default), `podman` or a full path to the executable (env
   `AI_REX_DOCKER_GUARD__ENGINE`). With podman, a stopped `podman machine` is started once before the container.

5. Optional LiteLLM proxy (compose profile `proxy`): copy `litellm_config.yaml.example` to `litellm_config.yaml`.

Not needed for quick development: `--local-tools` runs tools on the host without the guard.

Sources: `Dockerfile`, `docker-compose.yml`, `guard/entrypoint.py`, `guard/wsstate.py`, `ai_runtime_rex/core/guard/` (`copyin.py`, `copyvol.py`, `copypull.py`, `sync.py`, `changeset.py`, `copyapply.py`, `copyreview.py`, `copyclean.py`) in this repository, 2026-12-01; design `docs/design/2026-12-01-guard-copy-mode.md`; timings from the phase 2 live run (podman, 2026-12-01).

In guard mode the container is the security boundary; rex does not apply the bash whitelist or deny-list as protection there.
