# Run the guard in Docker on Linux

rex itself runs on the host; only the tool-execution guard runs in a container (`guard/entrypoint.py`, image
`ai-rex-guard:latest`). Tested layout: stock Linux (Linux Mint, Docker CE).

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

3. uid: the container runs as uid/gid 1000 (`guarduser`) and writes into the bind-mounted workspace. If your uid is
   not 1000 (`id -u`), files cannot be written. Either change `--user "1000:1000"` in `ai_runtime_rex/core/guard/__init__.py`
   and `user:` in `docker-compose.yml` to your `id -u`:`id -g`, or give uid 1000 write access to the workspace.

4. Network: `none` by default (`docker_guard.network_mode`). `docker_guard.network: true` drops the `--network` flag
   so the container gets the engine's default networking. `GUARD_ALLOWED_DOMAINS` is only a policy inside the
   guard and limits `net.fetch` only, NOT `bash`: with the network on, `curl`, `wget` or a script in the container reach any host. It needs a network mode other than `none` to have any effect. `docker_guard.network` takes true/false/yes/no/on/off/1/0; any other word is a config error. A configured engine that is not installed stops ai-rex with an error; it never falls back to local tools by itself.

   Engine: `docker_guard.engine` is `docker` (default), `podman` or a full path to the executable (env
   `AI_REX_DOCKER_GUARD__ENGINE`). With podman, a stopped `podman machine` is started once before the container.

5. Optional LiteLLM proxy (compose profile `proxy`): copy `litellm_config.yaml.example` to `litellm_config.yaml`.

Not needed for quick development: `--local-tools` runs tools on the host without the guard.

6. What the guard protects of your repository (and what not). The container sees the workspace read-write and your
   `.git` read-only, so a command in it cannot plant a hook or change `.git/config`. Limits:

   - **Case-insensitive hosts (Windows, macOS):** the read-only mount only covers the exact path `/workspace/.git`;
     `/workspace/.GIT/hooks/...` reaches the same host folder past it. rex therefore snapshots the git control files
     (`.git/config`, `hooks/*`, `info/*`, the `core.hooksPath` folder) at start, checks them after every guard call
     and before every git command of rex, restores the snapshot bytes, stops the guard tools and names the files in a
     loud error. Native Linux needs no such check (the mount is enough), but it runs there too.
   - Guard mode refuses to start for: submodules and nested repositories, a scan that hits the 50000-directory cap,
     a symlinked `.git`, and a `core.hooksPath` folder inside the workspace that does not exist yet.
   - A nested repository created during the session is reported at the next git command of rex and at session end;
     an IDE that scans for repositories can run its config before that.
   - **Not covered:** host hook managers (pre-commit, lefthook, husky, `package.json` scripts, Makefile) read their
     commands from workspace files the container can write; rex prints a warning at session end when those files
     changed. Review the diff before you commit, or commit with `--no-verify`.
   - Podman: tested on Windows with a podman machine; on rootless Linux podman, file ownership of the mounted
     workspace and SELinux labels may need extra options (not tested).

Sources: `Dockerfile`, `docker-compose.yml`, `ai_runtime_rex/core/guard/` (`__init__.py`, `gitprotect.py`, `gitwatch.py`, `engine.py`) in this repository, 2026-11-30.

In guard mode the container is the security boundary; rex does not apply the bash whitelist or deny-list as protection there.
