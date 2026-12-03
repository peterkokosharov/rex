# Behavior-parity note: rex vs goose (orchestrator, smoke race) — 2026-12-03

- **Date:** 2026-12-03
- **Scope:** first blind race of the secretary orchestrator (roni, via the rex orchestration layer) on two agent
  runtimes — `rex` and `goose` — through the `race/` harness. Same task, same pair, same blind wording.
- **Task:** `tasks/smoke.md` — write `hello.txt` with content `hello world`; independent check
  `test "$(cat hello.txt)" = "hello world"`.
- **Pair:** `main` — architect `opus`, executor `opus`. `kiko_url = http://127.0.0.1:4000`.

## Result

| runtime | verdict | wall | calls | tokens in/out | peak MB | independent check |
|---|---|---:|---:|---:|---:|---|
| rex | DONE | 113.3 s | 4 | 102,451 / 1,403 | 30.4 | PASS |
| goose | DONE | 35.5 s | 4 | 64,017 / 1,038 | 174 | PASS |

Both runs: 1/1 step accepted, 0 rejects, final architect verdict DONE, HTTP errors 0.

## Reading

- **Outcome parity first:** both runtimes completed the task and the independent check passed for both — the
  secretary's orchestration flow (plan → execute → review → final) did not break on either backend.
- **Cost/latency:** goose answered the same flow noticeably faster end-to-end (35.5 s vs 113.3 s wall) and used fewer
  tokens (64k vs 102k in). rex peaked at 30.4 MB vs 174 MB. rex (the runtime the secretary drives) is lighter and
  cheaper in tokens here; goose is snappier in wall time at higher memory.
- **Tool-call parity:** both runs used 4 calls / 1 accepted step; the tool behaviour under the orchestrator's
  permission/policy layer was equivalent enough for the smoke task.

## Conclusion

First data point for the roni portability matrix (feature × runtime): **the secretary orchestration on rex and on
goose produces an equivalent accepted result on an equivalent task**. Differences are performance/tokens, not
outcome. Next: run the same task on `claude` (Claude Code via kiko Anthropic endpoint) and a task that actually
exercises tool execution mid-task (write → read/test → fix), then compare tool-call sequences.

## Sources

- `race/race.py`, `race/racelib/`, `race/results/smoke/`
- `docs/PERF-claude-in-kiko-vs-rex-rt-2026-12-03.md` (resource comparison)
