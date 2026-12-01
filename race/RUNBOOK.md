# RUNBOOK - set up and run the race alone

For a Sonnet-class model (or a person) on a bare Linux box with Docker. Do the steps in order. Each step ends with
"Done when"; do not go on until it is true. Run everything from the `race/` folder of the rex repository
(`cd <rex checkout>/race`). Never print or store API keys; this race needs none (kiko holds them).

## 1. Prerequisites

Run:

    python3 --version        # 3.12 or newer
    git --version
    docker --version         # or: podman --version
    docker info >/dev/null && echo docker-ok
    docker run --rm hello-world | head -3
    df -h . | tail -1        # at least 15 GB free for the image and runs

If Docker needs sudo, add the user to the `docker` group and log in again; do not run the race as root.
Done when: Python >= 3.12, git and the engine answer, `docker info` works without sudo, and 15 GB are free.

## 2. kiko is running and lists the models

kiko is the model gateway (default `http://127.0.0.1:4000`). Check:

    curl -s http://127.0.0.1:4000/v1/models | python3 -c "import sys,json; print('\n'.join(m['id'] for m in json.load(sys.stdin)['data']))"

Pick the architect model (stronger, plans and reviews) and the executor model (does the steps) from that list;
use the names exactly as printed. If kiko is elsewhere, put its URL in `race.toml` (step 3). If it is not running,
start it as its own README says, then repeat. Anthropic format must work too (Claude Code uses it):
`curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:4000/v1/messages -X POST -H 'content-type: application/json' -d '{}'`
should print a 4xx code (not 000, not 404).
Done when: the model list prints and contains your two models.

## 3. Write the config

    cp race.example.toml race.toml

Edit `race.toml`: set `architect` and `executor` to the two names from step 2; `runtimes` to the ones you want
(`rex`, `claude`, `goose`); more pairs go in `[[pair]]` tables (the pair in `[race]` is named `main`). Defaults:
`time_cap_min = 180`, `max_rejects = 2`, `engine = "auto"`.
Done when: `python3 race.py check` shows no FAIL line except `image ... exists` (the image is built next).

## 4. Build the image

    python3 race.py build

It archives this repository's committed HEAD (commit your changes first if you want them in), then builds
`race-devbox:1` (about 10 minutes; downloads Node, Claude Code, goose, rex dependencies). If a download fails,
rerun it. The box needs internet for this step only.
Done when: the command exits 0 and `python3 race.py check` ends with no FAIL line.

## 5. Smoke run (a tiny task, a few minutes)

    python3 race.py run --smoke
    python3 race.py status --smoke

Every runtime x pair writes `hello.txt`. Expect `DONE` for each. A run that prints `PAUSED` hit a limit or a
harness failure: read the message, fix it (see Troubleshooting), run the same command again to resume.
Then: `python3 race.py report --smoke` (runs the independent check; look at `results/smoke/REPORT.md`).
Done when: status lists every combination with a verdict, the report exists, and `docker ps -a` shows no `race-*`
container left over (finished runs remove theirs).

## 6. Real run

    python3 race.py run                       # all pairs x all runtimes, one after another
    python3 race.py run --pair main --runtime rex   # or one combination

A full run takes hours (cap 180 min of plan and steps per run, plus the final check). Run it in `tmux` or with
`nohup python3 race.py run > race.log 2>&1 &` and look at `python3 race.py status` now and then. If the process
or the machine stops, run the same command again: it resumes. Exit code 3 means at least one run is paused.
Done when: `status` shows a RESULT (verdict) for every combination and no `IN PROGRESS` line.

## 7. Report

    python3 race.py report

Writes `results/REPORT.md` and `results/REPORT.html` and runs each task's test command in a fresh container
(cached in `verify/`; `--recheck` repeats, `--no-verify` skips). Open the HTML in a browser. Read the independent
check and the suspicious list before the verdicts. Per run, `runs/<run>/TRANSCRIPT.md` and `conversation/` show
everything that was said; `git --git-dir=runs/<run>/_harness/evidence.git log --stat` shows what changed per call.
Done when: both report files exist and the table has one row per finished run.

## 8. Cleanup

    python3 race.py cleanup            # removes race-* containers and the race-net network
    python3 race.py cleanup --images   # also removes the image race-devbox:1

`runs/`, `results/`, `verify/` stay (they are git-ignored); delete them by hand when you no longer need them.
Done when: `docker ps -a --filter name=race-` is empty.

## Troubleshooting

- `PAUSED: proxy could not reach kiko`: kiko is down or `kiko_url` is wrong; fix, rerun.
- `PAUSED: model/account limit`: wait, rerun (the call is repeated, its time not counted).
- A call hangs and the box cannot reach the proxy: a host firewall (ufw/firewalld) blocks the Docker bridge to the
  host. Allow traffic from the `race-net` subnet (`docker network inspect race-net`) to the gateway address, or set
  `proxy_bind` and `proxy_host` in `race.toml`.
- Podman: the proxy listens on all interfaces during a run; prefer Docker, or set `proxy_bind` / `proxy_host`.
- A model name rejected by kiko: copy it exactly from step 2.
- Wrong prices or a new model: edit `prices.toml` (source URL and date), then `python3 race.py report`; the cost
  in `RESULT.json` is fixed at the end of a run, so the report shows what `RESULT.json` holds.
