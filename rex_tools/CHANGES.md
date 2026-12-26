# Changes

## 0.1.0 (unreleased)

First cut: the permission rules, the guard client, the native helper, the sanitizer and the file, edit, shell, git,
web and diagram tools of the rex app moved out of `ai_runtime_rex` and `rex_rt` into this library, behaviour
unchanged. New: the host seam `rex_tools.host` (`configure`, `reset`; defaults work without a host), the package
exports with the aliases `Verdict = RuleVerdict` and `Guard = GuardClient`, `examples/`, README.

Changed with rex 0.5.5 (details in the root `CHANGELOG.md`): the guard copy survives a broken or type-changing push,
`docker_guard.read_only` refuses entries that name nothing, `render_diagram` respects it, `get_guard_client` refuses a
configuration stricter than the running guard, `git` syncs before the `pre_tool` hook.
