# Performance report: `claude-in-kiko` vs `rex rt`

Date: 2026-12-03  
Author: Iceman Free (opencode)  
Scope: local performance smoke test, not a full benchmark  
Status: report only, no code fix applied

## Goal

Compare the local footprint and output quality of:

- `claude-in-kiko` — Claude Code launched through the local kiko gateway
- `rex rt` — rex one-shot runtime

The question was practical: is rex lighter/competitive enough as a human tool, without caring about model cost?

## Environment

- Machine: `<host>` (Linux Mint 22.3, kernel 7.0.0-44-generic, x86_64)
- Kiko gateway: `http://127.0.0.1:4000/health` returned `{"status":"ok"}`
- Claude launcher: `~/ai_runtime/run-claude-kiko.sh` (symlinked as `claude-in-kiko`)
- Rex: `rex rt` / ai-rex 0.4.0, branch `refactor/ai-runtime-rex` @ `fcad0e9`
- Model: `nemotron-ultra` (same model requested for both runs)
- Measurement: `/usr/bin/time -v`

## Task

Same prompt, 3 sequential runs per tool:

```text
Write a small Python homework: implement is_prime(n: int) -> bool and add 3 simple assert tests. Output only the code.
```

Rex command:

```bash
rex rt -i "<prompt>" --no-tools -m nemotron-ultra
```

Claude-in-kiko command:

```bash
claude-in-kiko -p "<prompt>"
```

## Results

| Tool | Run | Wall | Max RSS | User CPU | Sys CPU | CPU % | Format |
|---|---:|---:|---:|---:|---:|---:|---|
| claude-in-kiko | 1 | 5.28s | 223,108 kB (~218 MB) | 1.43s | 0.22s | 31% | OK |
| claude-in-kiko | 2 | 5.87s | 223,524 kB (~218 MB) | 1.40s | 0.23s | 27% | OK |
| claude-in-kiko | 3 | 5.09s | 222,228 kB (~217 MB) | 1.41s | 0.22s | 32% | OK |
| rex rt | 1 | 3.50s | 33,340 kB (~33 MB) | 0.36s | 0.03s | 11% | TOOL_JSON |
| rex rt | 2 | 6.04s | 33,524 kB (~33 MB) | 0.34s | 0.04s | 6% | TOOL_JSON |
| rex rt | 3 | 3.82s | 33,648 kB (~33 MB) | 0.35s | 0.04s | 10% | TOOL_JSON |

Format legend:

- `OK` — clean Python code with `is_prime` and asserts.
- `TOOL_JSON` — output was tool-shaped JSON instead of plain code, despite `--no-tools` and "Output only the code".

## Observations

### Performance: rex wins clearly

- **Memory:** rex used ~33 MB max RSS vs ~218 MB for Claude Code CLI. That is roughly **6.6x less resident memory**.
- **Local CPU:** rex used ~0.39-0.40s user+sys vs ~1.63-1.66s. That is roughly **4x less local CPU time**.
- **CPU busy %:** rex stayed around 6-11%, claude-in-kiko around 27-32%.

For a local/human-in-the-loop tool, this is a real advantage: rex feels light.

### Output contract: claude-in-kiko wins this sample

- claude-in-kiko returned clean code in 3/3 runs.
- rex returned tool-shaped JSON in 3/3 runs. The code inside was plausible, but the output contract was violated.

Example rex shape (truncated):

```json
{"tool": "write", "path": "prime.py", "content": "def is_prime(n: int) -> bool:\n    ..."}
```

This was observed with `rex rt --no-tools -m nemotron-ultra`.

### Latency: inconclusive

Wall time is close and noisy because both paths wait on the model/gateway. Rex had two faster runs and one similar/slower run. With 3 samples, no latency winner should be declared.

## Verdict

Rex is **materially lighter** than Claude Code through kiko in this local setup. On this small sample it is not yet more reliable on output format compliance in one-shot `--no-tools` mode.

The good news: the footprint win is already real; the format issue looks like a prompt/contract behavior issue, not a heavyweight architecture problem.

## Suggested next check

1. Reproduce why `rex rt --no-tools` emits tool-shaped JSON for a plain-code prompt.
2. Fix the output contract (or prompt shaping) so `--no-tools` means plain answer.
3. Re-run the same 3x3 test. Target: **3/3 OK format at ~33 MB RSS**.

## Raw artifacts

Temporary local outputs from this run were written under `/tmp/opencode/perf-rex-kiko/` during the test session.

## After pull (`fcad0e9` -> `1edb420`)

Retested on 2026-12-03 after `git fetch` + `git pull --ff-only`. Rex was run from the updated repo source (`PYTHONPATH=~/rex .venv/bin/python -P -m runtime ...`) because the installed `~/.local/share/ai-rex` copy was not rebuilt.

| Tool | Run | Wall | Max RSS | User CPU | Sys CPU | CPU % | Format |
|---|---:|---:|---:|---:|---:|---:|---|
| claude-in-kiko | 1 | 4.25s | 223,740 kB (~218 MB) | 1.36s | 0.22s | 37% | OK |
| claude-in-kiko | 2 | 6.41s | 223,752 kB (~218 MB) | 1.48s | 0.23s | 26% | BAD* |
| claude-in-kiko | 3 | 4.44s | 223,368 kB (~218 MB) | 1.28s | 0.23s | 34% | OK |
| rex rt (repo, 1edb420) | 1 | 3.23s | 33,520 kB (~33 MB) | 0.35s | 0.04s | 12% | OK |
| rex rt (repo, 1edb420) | 2 | 3.35s | 33,464 kB (~33 MB) | 0.38s | 0.02s | 12% | TOOL_JSON |
| rex rt (repo, 1edb420) | 3 | 4.01s | 33,356 kB (~33 MB) | 0.35s | 0.03s | 9% | TOOL_JSON |

`BAD*` for claude-in-kiko run 2 was not bad code — the CLI asked for permission to write a file: `I need your permission to write the file. Please allow the write operation to proceed.` That is a behavior/permission-mode artifact, but it still means the requested plain-code contract was not fulfilled in that run.

### Delta

- **Rex improved:** 0/3 OK -> 1/3 OK on output format. The tool-JSON habit is reduced but still present (2/3).
- **Rex footprint unchanged:** still ~33 MB RSS, ~0.37-0.40s CPU. The memory/CPU advantage remains clear.
- **Claude-in-kiko footprint unchanged:** still ~218 MB RSS. One run hit a permission prompt instead of returning code.

### Updated verdict

Rex is still the clear winner on local footprint. After the pull, format compliance improved but is not yet reliable enough to call it done; it needs another pass on the `--no-tools` plain-answer contract, then the same 3x3 retest.

## After fix pull (`78a6231` -> `899b31f`)

Retested on 2026-12-03 after pulling `899b31f` (includes `ai_runtime_rex/core/agent/llm_turn.py` no-tools prompt fix and `tests/test_no_tools_prompt.py`). Rex run from updated repo source.

| Tool | Run | Wall | Max RSS | User CPU | Sys CPU | CPU % | Format |
|---|---:|---:|---:|---:|---:|---:|---|
| claude-in-kiko | 1 | 5.76s | 224,032 kB (~219 MB) | 1.35s | 0.21s | 27% | OK |
| claude-in-kiko | 2 | 5.62s | 223,116 kB (~218 MB) | 1.41s | 0.22s | 28% | BAD* |
| claude-in-kiko | 3 | 20.56s | 223,320 kB (~218 MB) | 1.63s | 0.26s | 9% | OK |
| rex rt (repo, 899b31f) | 1 | 3.95s | 33,492 kB (~33 MB) | 0.37s | 0.04s | 10% | OK |
| rex rt (repo, 899b31f) | 2 | 4.43s | 33,564 kB (~33 MB) | 0.37s | 0.02s | 9% | OK |
| rex rt (repo, 899b31f) | 3 | 4.41s | 33,712 kB (~33 MB) | 0.36s | 0.03s | 8% | TOOL_JSON |

`BAD*` for claude-in-kiko run 2 was a permission prompt: `The file write requires permission. Once granted, the code will be saved to is_prime.py.`

### Delta

- **Rex format improved again:** 1/3 OK -> 2/3 OK. Still one stray tool-JSON in 3 runs, so not fully stable yet.
- **Rex footprint still excellent:** ~33 MB RSS, ~0.39-0.41s local CPU. No regression.
- **Claude-in-kiko** remains heavy (~218-219 MB RSS) and had another permission-prompt artifact; run 3 was slow but correct.

### Current verdict

Rex is close: lightweight win is solid, and `--no-tools` plain-answer behavior is much better after 899b31f. One more pass is needed for 3/3 format reliability on this smoke test.
