# Independent reviews summary — rex, 2026-12-03

Date: 2026-12-03
Scope: independent review wave on `refactor/ai-runtime-rex` (commits `2ca491b` / `0cb1b50` / `fcad0e9`), the
2026-12-03 local performance smoke (`claude-in-kiko` vs `rex rt`) and the `--no-tools` tool-JSON fix experiment.

These are **records, not maintained documents**: reviewer findings were written during the session, corrected in
this session's chat where they disagreed with the code, and are kept as the source of truth for what was seen.

## Wave at a glance

| Reviewer | Tool | Commit reviewed | Verdict | Overall (1-10) |
|---|---|---|---|---|
| Big Pickle | opencode | `2ca491b` (run) | Ship-with-fixes | **7.5** |
| DeepSeek | opencode | `2ca491b`, draft of `0cb1b50` | Fix R1-R4 + docs before release | **7.5** (revised down from draft 8) |
| Flint | opencode (Flint 40B Free) | `0cb1b50` (code identical to `2ca491b`) | Safety core good; docs/CLI drift | **6** |
| Iceman | opencode (Iceman Free) | `fcad0e9` | Usable, security-conscious; small real defects | **7.5** |

Big Pickle's headline: **"strong engineering, fragmented UX. Ship-with-fixes."** Overall 7.5 — usable now; fix R1-R4
and D1 for a confident 8.5.

DeepSeek's final (cross-checked) verdict: strong guard, genuinely good failure-mode thinking; main work before release
= docs/code alignment (the "stdlib only" claim is false) + fix R1-R4. Final overall **7.5** (draft 8 revised after
confirming R1-R3 in code).

Flint's bottom line: the safety core (guard isolation, compaction, embed facade, `rex rt` wiring) is in good shape;
main risks = documentation drift and the still-present dual CLI/library surface; stale test evidence; overall **6**.

Iceman's bottom line: solid security fundamentals, not yet "one coherent product" (`rex rt` vs `ai-rex` diverge in
config/model UX; `rex rt` ignores `rex.config`). Overall **7.5**.

## Scores (1-10, by area)

| Area | Big Pickle | DeepSeek (final) | Flint | Iceman |
|---|---:|---:|---:|---:|
| Structure | 7 | 8 | 5 | 8 |
| Code quality | 8 | 7 | 5 | 7 |
| Architecture | 7 | 8 | 6 | 7 |
| Testing | 8 | 6 | 6 | 6 |
| Security | 8 | 8 | 7 | 8 |
| Documentation | 8 | 7 | 5 | 7 |
| Packaging | 8 | 7 | 7 | 7 |
| **Overall** | **7.5** | **7.5** | **6** | **7.5** |

Where the three first-run/first-read reviewers disagree most: **docs** (Flint 5 vs the others 7-8) and **testing**
(Big Pickle ran the suite: 3902 passed / 15 failed / 54 skipped; Flint and DeepSeek did not run it).

## Confirmed findings cluster (cross-checked by more than one reviewer)

- **R1** — `Agent.stream` worker/session cleanup leak on early close. Confirmed by Big Pickle, DeepSeek and Flint.
  Highest-value embedder finding.
- **R2** — `path_fits_choice` misclassifies Windows paths on POSIX hosts. Confirmed by Big Pickle, DeepSeek, Flint, Iceman.
- **R3** — `is_loopback` does not unwrap IPv4-mapped IPv6; fails closed (safe, false negative). Confirmed by all.
- **R4** — flaky test relies on `iterdir()` order. Confirmed by Big Pickle, DeepSeek, Flint, Iceman.
- **D1** — two prompts, two configs, two models; `rex rt` ignores `rex.config`; biggest coherence gap. Confirmed by all.
- **D2** — guard auto-applies ordinary workspace writes; docs need the explicit threat-model sentence. Confirmed by all.
- **D3** — local file tools reject absolute paths; model wastes a turn. Confirmed by all.
- **D4** — `docs/design/STATUS.md` drift on sub-agents. Confirmed by all.
- **D5** — installer checks the guard image exists, not that it is compatible. Confirmed by all; stale image surfaced as
  `Guard error: Method not found: ws.changes` on first sync.

## Findings from the third reviewers / independent follow-ups

- **DeepSeek-only** (cross-checked, mostly missed by the first two): false "stdlib only" dependency claim (real: `py-vision-free`,
  `ai_runtime_rex.cli.app` imports); dead `core/security` package (shipped, untested in production); alias packaging gap
  (`orchestrator`, `rex_runtime_lib` promised, not shipped); stale tracked `test-results.txt`; doc-link coverage gap;
  JSONL bridge claimed as used by C++/Qt/web front-ends which are not in the tree; `--allow`/`--deny` flags do not exist;
  large modules.

## Performance and runtime behaviour (2026-12-03)

- **Perf**: `claude-in-kiko` vs `rex rt` on `is_prime` homework, same model `nemotron-ultra`, 3x3 runs.
  - `claude-in-kiko`: ~218-219 MB RSS, 1.4-1.6 s user CPU, ~5.7 s wall; format OK 2/3 (one permission-prompt artifact).
  - `rex rt`: ~33 MB RSS, ~0.37-0.40 s CPU, ~4.4 s wall; format OK 2/3 after the no-tools prompt fix, 3/3 after the
    experimental local detector/nudge fix (see `docs/REPORT-no-tools-tool-json-fix-2026-12-03.md`).
  - rex is ~6.6x lighter on RSS and ~4x lighter on local CPU; latency comparable.
- **`--no-tools` stray tool-JSON**: root cause = leak detector missing `{"tool": ...}` shapes + wrong nudge in no-tools
  mode. Experimental fix in working tree, tested 3/3 OK, **not committed** (fix belongs to the agent team; report kept).

## Dispositions

- All four reviews are **published** as records; corrections made in this session's chat are not written into the files
  (reports are records, not maintained).
- No code fixes were applied by the reviewing side (except the documented, reverted working-tree experiment).
- Findings carried forward for the team: R1-R4, D1-D5 as the top priority; perf and no-tools behaviour validated.

## Sources

- `docs/BIG_PICKLE_REVIEW.md`, `docs/DEEPSEEK_REVIEW.md`, `docs/FLINT_REVIEW_2026-12-03.md`, `docs/ICEMAN_REVIEW_2026-12-03.md`
- `docs/PERF-claude-in-kiko-vs-rex-rt-2026-12-03.md`, `docs/REPORT-no-tools-tool-json-fix-2026-12-03.md`
- `docs/DESIGN-orchestration.md` (orchestration design, revision 3)
- `rex/race/` (blind race harness for runtime comparison)
