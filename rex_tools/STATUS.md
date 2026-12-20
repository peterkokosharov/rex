# Status of rex_tools

| Item | State |
|---|---|
| Design | done (spec `2026-12-20-rex-layers-spec.md`, step 6; plan `2026-12-20-step6-rex-tools-plan.md`) |
| Built | 0.1.0, moved from `ai_runtime_rex/core` (permissions, guard, native, security) and `rex_rt` (tools); host seam `rex_tools.host`; native helper builds into `rex_tools/native/` |
| Reviewed | pending (independent review by a stronger model after step 6; breaker round 6f) |
| Released | not yet (workflow `publish-rex-tools.yml`, tag `rex-tools-v0.1.0` after `rexlib-py` 0.9.1 is on PyPI) |
| Haiku README run | pending (a Haiku agent with only the README runs the examples and `tests/test_rex_tools.py`) |

Size: see `tests/test_app_budget.py` (`PACKAGE_BUDGET["rex_tools"]`).
Known limits: the guard needs Docker or Podman; the rules are a gate and not a sandbox by themselves; 46 known
bypasses of the rules are recorded in `tests/breaker/` and must not grow.
