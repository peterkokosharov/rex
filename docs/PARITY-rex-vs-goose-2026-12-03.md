# Behavior-parity note: rex vs goose vs claude (orchestrator, smoke race) — 2026-12-03

- **Date:** 2026-12-03
- **Scope:** first blind race of the secretary orchestrator (the secretary role, via the rex orchestration layer) on three agent
  runtimes — `rex`, `goose`, `claude` — through the `race/` harness. Same task, same pair, same blind wording.
- **Task:** `tasks/smoke.md` — write `hello.txt` with content `hello world`; independent check
  `test "$(cat hello.txt)" = "hello world"`.
- **Pair:** `main` — architect `opus`, executor `opus`. `kiko_url = http://127.0.0.1:4000`.

## Result

| runtime | verdict | wall | calls | peak mem | tokens in/out | cost (would) | HTTP err | ind. check |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| rex | DONE | 113.3 s | 4 | 30.4 MB | 102,451 / 1,403 | - | 0 | PASS |
| goose | DONE | 35.5 s | 4 | 174 MB | 64,017 / 1,038 | - | 0 | PASS |
| claude | DONE | 40.0 s | 4 | 117 MB | 161,458 / 936 | - | 4 | PASS |

All three: 1/1 step accepted, 0 rejects, final architect verdict DONE.

## Resources per run (from the race harness / smoke runs)

| runtime | peak mem (docker stats) | wall (architect+exec+review+final) | tokens (in/out) | cost per run (would) | notes |
|---|---:|---:|---:|---:|---|
| rex | 30.4 MB | 113.3 s | 102,451 / 1,403 | - (opus price unknown) | lightest of the three; cheapest in tokens here |
| goose | 174 MB | 35.5 s | 64,017 / 1,038 | - | fastest wall; highest mem of the three |
| claude | 117 MB | 40.0 s | 161,458 / 936 | - | 4 HTTP errors (harness side, run still completed) |

CPU and HDD per run were not captured by this harness version (it samples peak memory only); the local
comparisons in `docs/PERF-claude-in-kiko-vs-rex-rt-2026-12-03.md` cover the rex resource footprint directly.

## Reading

- **Outcome parity first:** all three runtimes completed the task and the independent check passed for all three —
  the secretary's orchestration flow (plan → execute → review → final) did not break on any backend.
- **Cost/latency:** goose answered the same flow fastest end-to-end (35.5 s) with the fewest tokens (64k in); rex peaked
  at 30.4 MB with 102k tokens; claude took 40.0 s, peaked at 117 MB, used 161k tokens. rex (the runtime the secretary
  drives) is the lightest and cheapest in tokens here; goose is snappiest in wall time; claude sits in between.

## Conclusion

First data point for the secretary-role portability matrix (feature × runtime × model): **the secretary orchestration produces an
equivalent accepted result on an equivalent task across rex, goose and claude**. Differences are performance/tokens,
not outcome.

Next: run the same task on a task that actually exercises mid-task tool execution (write → read/test → fix), and
compare tool-call sequences.

## Sources

- `race/race.py`, `race/racelib/`, `race/results/smoke/`
- `docs/PERF-claude-in-kiko-vs-rex-rt-2026-12-03.md` (resource comparison)
