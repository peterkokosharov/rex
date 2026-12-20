# Report: `rex rt --no-tools` stray tool-JSON

Date: 2026-12-03  
Author: Iceman Free (opencode)  
Status: small local fix tested in working tree; **not committed/pushed**

## Symptom

In one-shot `--no-tools` mode, Nemotron sometimes answered with tool-shaped JSON instead of plain text/code, despite no tools being offered:

```json
{"tool": "write", "path": "prime.py", "content": "def is_prime(...): ..."}
```

Observed in the 3x3 perf smoke test:

- before 56bc3ab: 0/3 OK
- after 56bc3ab: 1/3 OK
- after 899b31f: 2/3 OK
- after this local fix: 3/3 OK (small smoke, same prompt/model)

## Root cause

Two small gaps:

1. **Leak detector missed the shape.** `ai_runtime_rex/core/agent/markup.py` detected `{"tool_calls":...}`, `{"tool_use":...}`, and XML invoke/function_calls, but **not** `{"tool": ...}` / `{"tool_name": ...}`. The Nemotron stray was `{"tool":"write",...}`, so it passed as normal content.
2. **No-tools nudge was wrong.** When a leak was detected, the loop nudged with `NUDGE_LEAKED`: "Call the tool through the tool interface..." In `--no-tools` mode there is no tool interface, so that nudge can reinforce the wrong behavior.

## Small fix (working tree)

Files changed:

- `ai_runtime_rex/core/agent/markup.py` — extend `_LEAK_START` to also match `{"tool":` and `{"tool_name":`.
- `ai_runtime_rex/core/agent/llm_turn.py` — add `NUDGE_LEAKED_NO_TOOLS`.
- `ai_runtime_rex/core/agent/loop.py` — use `NUDGE_LEAKED_NO_TOOLS` when a leaked tool call happens and no tools are offered (`not (self.policy.offer_tools and self.tool_schemas)`).

No new dependencies, no architecture change.

## Verification

Existing tests:

```bash
.venv/bin/python -m pytest tests/test_no_tools_prompt.py -q
# 2 passed
```

Detector sanity:

```py
leaked_tool_call('{"tool":"write","path":"prime.py","content":"..."}') == True
```

Smoke retest (same prompt as perf report, `nemotron-ultra`, `rex rt --no-tools`, repo source):

| Run | Result |
|---:|---|
| 1 | OK |
| 2 | OK |
| 3 | OK |

## Caveats / next steps

- **3 runs is not proof.** Run 5-10 runs before calling it fixed.
- **Detector is heuristic.** `{"tool": ...}` could false-positive on a legitimate JSON answer that happens to use a `tool` key. Risk is low in plain-answer mode; nudge asks for plain text/code.
- **Better long-term fix:** when `--no-tools`, also strip/salvage leaked tool JSON if nudges exhausted (e.g. extract `content` from a write-like object) instead of returning raw JSON. Only if seen in practice; keep simple for now.
- **Consider adding a regression test** for `{"tool":"write",...}` textual leak in no-tools mode.

## Suggested commit

After 5/10-run confirmation:

```text
fix: detect textual {"tool":...} leaks and nudge plainly in no-tools mode
```
