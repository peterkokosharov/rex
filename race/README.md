# race - a blind race for coding-agent runtimes

Runs one coding task with several agent runtimes (rex, Claude Code, goose) and one or more architect/executor model
pairs, then writes a report. It is meant to run at home on Linux with Docker (podman also works), driven by one
config file. Python standard library only on the host; everything else lives in a container image.

The task in `tasks/ip-inventory.md` is based on the author's own public repository
github.com/peterkokosharov/IpInventoryApi.

## Why blind

The agents are only given plain work assignments ("you are the architect / the developer on this task"). The words
race, compare, measure and time pressure never appear in a prompt (a unit test checks that), the box has nothing
that observes them, and the same wording is used for every runtime and pair. So no agent can play to the clock or
to a scoreboard, and a difference in the result is a difference in runtime and model, not in what they were told.
All measuring happens on the host, outside the box.

## How it works

```
 host (your Linux box)                                 box (container, one per run)
 +-----------------------------------------+          +---------------------------+
 | race.py  reads race.toml                |          | /work  (the task's files) |
 |  for each pair x runtime:               |  docker  |  rex | claude | goose     |
 |   architect: PLAN.md ------------------>|  exec -->|  (one fresh process per   |
 |   per step: executor does it            |          |   call; the roles share   |
 |             architect reviews           |          |   only the files in /work)|
 |             ACCEPT / REJECT (max_rejects)|         +------------+--------------+
 |   architect: VERDICT.md (DONE/NOT DONE) |                       | model requests
 |                                         |                       v
 |  usage proxy (per run) <----------------+-----------------------+
 |    counts tokens per call, model, role  |
 |    forwards unchanged to kiko ----------+--> kiko (127.0.0.1:4000)  --> the models
 |  memory sampler (docker stats, every 3s)|      OpenAI /v1 and Anthropic endpoints
 |  evidence git: /work committed after    |
 |    every call (hidden bare gitdir)      |
 +-----------------------------------------+
```

- **Config:** `race.toml` (see `race.example.toml`). Model names are exactly what `python3 race.py models` prints.
  `claude` means Claude Code talking to kiko's Anthropic endpoint; rex and goose use kiko's OpenAI `/v1`.
- **Proxy:** one per run, on the host. Reads the `usage` block of every response (plain JSON or stream, both formats)
  and writes `usage.jsonl`. On Docker it listens only on the gateway of a private network (`race-net`), not on the LAN.
- **Evidence:** after every call `/work` is committed to `runs/<run>/_harness/evidence.git`. Deleted or edited tests,
  docs that claim more than the code, reviews that accept without looking: `git --git-dir=<that dir> log --stat`.
- **Records:** `conversation/NN-<role>-<step>.md` (every prompt and answer), `TRANSCRIPT.md`, `RESULT.json`.
- **Failures kept apart:** a model limit (HTTP 429/529, "usage limit") or a harness failure (container died, kiko
  unreachable) pauses the run and the call is repeated on resume; its time is not counted. They are listed in
  `RESULT.json` under `harness_side`, separately from `model_side` (runtime errors, call timeouts).
- **Resume:** run the same command again. Finished runs are skipped; an interrupted run continues from its last
  call (the container is reused or rebuilt from `_harness/snapshot.tar`). `--fresh` starts a run over.
- **Prices:** `prices.toml` (USD per 1M tokens, source URL and date per model; Gemini and GPT slots say "fill in").
  Cost in the report is what the tokens would cost at list price, not what you paid. Unknown price = "-".
- **Report:** `python3 race.py report` writes `results/REPORT.md` and `results/REPORT.html` (no external assets):
  a runtime x pair table (verdict, wall time, calls, tokens, would-cost, rejects, peak memory), an independent check
  (the task's own test command in a fresh container from the final files, test count, pass/fail) and a suspicious
  list from the evidence git (tests deleted or edited, architect changing files, files outside /work, secret-looking
  strings; values are never printed).

## Task files

Markdown. An optional TOML block between two `---` lines is for the harness only (the agents get the text below it):
`setup`, `test` (exit 0 = pass), `count_regex` (group 1 = number of tests), `min_tests`, `timeout_min`.
The shipped `ip-inventory.md` expects `manage.py` in the root of `/work`; if a run puts it elsewhere the independent
check fails, and that is a finding too.

## Image and versions

`image/Dockerfile`: python 3.12-slim, Node v22.23.5, Claude Code 2.1.333 (npm), goose v1.61.1 (release binary), rex =
this repository's committed HEAD (`git archive`, commit written to `image/rex-commit.txt`; uncommitted changes are not
in the image), `kikolib>=0.3.1,<0.4` and `py-vision-free>=1.0.1,<2` from PyPI. Change the pins at the top of the
Dockerfile. Dummy API keys inside the box are placeholders; the real keys stay in kiko.

## Files

`race.py` CLI; `racelib/` (config, taskfile, prompts, parsing, runtimes, engine, proxy, run, prices, verify, report,
render); `prices.toml`; `tasks/`; `image/`; `race.example.toml`; `RUNBOOK.md`. Tests: `tests/test_race_harness.py`
in the repository's test folder (no Docker needed).

## Not covered / known limits

Runs are sequential on purpose. Linux x86_64 and aarch64 images are built; Windows and macOS are not supported.
Podman is best effort: the proxy then listens on all interfaces during a run (or set `proxy_bind` / `proxy_host`).
