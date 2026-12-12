<!--
Author: Peter Kokosharov <peter.kokosharov@gmail.com>
AI models: opencode/iceman-free
Licensed under MIT License
-->

# K1c Mint run (2026-12-12)

Branch: `rex-cli` (HEAD `a1d4f6d`, after pull). No product code changed.

## Task 1 (K1b F9): selftests

### `python3 kit-cli/tools/selftest_cheats.py`
- Last line: `SELFTEST-CHEATS: FAILED (15 of 183)`
- FAIL (3):
  - `tests: control: TC21 a real product bug -> TESTS-RED OK` — `check_done did not run to its end` / `GATE: TESTS-RED NOT OK (other RED=0, step RED=1, assertion RED=0)`
  - `tests: control: TC22 a plain failing assert -> TESTS-RED OK` — `check_done did not run to its end` / `GATE: TESTS-RED NOT OK (other RED=0, step RED=1, assertion RED=0)`
  - `tests: control: two named tests, both failing -> TESTS-RED OK` — `check_done did not run to its end` / `GATE: TESTS-RED NOT OK (other RED=0, step RED=1, assertion RED=0)`

### `python3 kit-cli/tools/selftest_toy.py`
- Last line: `SELFTEST-TOY: FAILED (12 of 16)`
- FAIL (4 visible in output):
  - `accept: GREEN gate + VERDICT: ACCEPT -> ACCEPTED C01 <sha12>` — gate RED (`check_done did not run to its end`, no token-signed OK line)
  - `accept: the accept commit is 'KIT: C01 accept' with the kit trailer` — wrong subject/trailer observed
  - `accept: the annotated tag rex-cli-kit-<sha12> is on the accept commit` — empty/missing tag
  - `accept: the step's tests and gate are frozen in KIT.sha256` — frozen-hash mismatch/missing entries

## Task 2 (K1c input): base gate

Command (per `kit-cli/tools/base-gate.sh` / README): `bash kit-cli/tools/base-gate.sh`
(`--ignore=tests/cli`, kit runner, quarantine deselects applied; dev venv `.venv-test`).

- Result: `BASE: RED` (runner exit 1)
- Summary: `4599 passed, 55 deselected, 8 warnings, 280 subtests passed in 331.81s (0:05:31)`
- RUN_PYTEST: `tests=4599 passed=4576 failed-or-error=24 other=0 code=0`
- JUNIT: `tests=4600, passed=4576, failed=0, errors=24, skipped=0`
- Runner errors: `1 process(es) started by the tests outlived the test process (pids [-15107]; killed): a detached child can act after the verdict`; `a test did not pass but the test process exited with 0 (exit status tampered)`

### Failures/errors (24)

| # | Test id | First error line | Guess |
|---|---|---|---|
| 1 | `tests.test_permission_rules.PrecedenceTests::test_table` | `two call records` | environment/harness: kit runner recorded duplicate call records; likely side effect of leaked child process / runner state on this machine (not a product assertion). |
| 2 | `tests.test_permission_rules.BashTests::test_assignment_first_word_never_allowed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 3 | `tests.test_permission_rules.BashTests::test_complexity_cap_prefix_deny` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 4 | `tests.test_permission_rules.BashTests::test_complexity_cap_timing_shapes` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 5 | `tests.test_permission_rules.BashTests::test_continuation_bypasses` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 6 | `tests.test_permission_rules.BashTests::test_deny_bypass_probes` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 7 | `tests.test_permission_rules.BashTests::test_fail_closed_probes` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 8 | `tests.test_permission_rules.BashTests::test_heredoc_bodies` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 9 | `tests.test_permission_rules.BashTests::test_more_wrappers_denied` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 10 | `tests.test_permission_rules.BashTests::test_multi_line_never_auto_allowed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 11 | `tests.test_permission_rules.BashTests::test_only_simple_commands_auto_allowed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 12 | `tests.test_permission_rules.BashTests::test_redirect_never_auto_allowed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 13 | `tests.test_permission_rules.BashTests::test_review_probes_denied_by_rm_rule` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 14 | `tests.test_permission_rules.BashTests::test_review_probes_never_allowed_in_local` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 15 | `tests.test_permission_rules.BashTests::test_scheduling_wrappers_stripped` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 16 | `tests.test_permission_rules.PathTests::test_normalize` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 17 | `tests.test_permission_rules.PathTests::test_search_inside_denied_read_path` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 18 | `tests.test_permission_rules.WhitelistAllowTests::test_guard_mode_runs_compound_unless_deny_or_ask` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 19 | `tests.test_permission_rules.WhitelistAllowTests::test_payloads_never_allowed_in_local` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 20 | `tests.test_permission_rules.WhitelistAllowTests::test_safe_table_still_allowed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 21 | `tests.test_race_harness.ConfigTests::test_errors` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 22 | `tests.test_review_fixes_webfetch.WebfetchHostTests::test_deny_not_bypassed` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 23 | `tests.test_review_fixes_webfetch.GitGlobalOptionTests::test_push_deny_sees_through_global_options` | `two call records` | environment/harness: duplicate runner call record (same runner anomaly). |
| 24 | `kit::runner` | `1 process(es) started by the tests outlived the test process (pids [-15107]; killed): a detached child can act after the verdict; a test did not pass but the test process exited with 0 (exit status tampered)` | environment/harness: a test leaked a detached child process (pid -15107 as reported); runner killed it and marked run RED. Likely related to the 23 "two call records" errors. |

## Notes

- No fixes applied. No product code touched.
- The 23 test-case errors share the identical `two call records` message (no assertion traceback in JUnit text), which points to the kit runner's record handling / a leaked-process side effect on this Mint environment rather than the named tests' own assertions.
