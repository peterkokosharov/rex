# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License

"""Parse permission rules and check bash and git commands against them. Prints one verdict per command."""

import tempfile

import _path  # noqa: F401  (checkout: puts rex_tools and rexlib on sys.path)
from rex_tools import PermissionRules, RuleParseError, parse_rule

CONFIG = {
    "allow": ["bash(git status)", "bash(ls *)"],
    "ask": ["bash(git commit *)"],
    "deny": ["bash(rm -rf *)", "bash(git push *)"],
}
CALLS = [
    ("bash", {"command": "git status"}),
    ("bash", {"command": "ls -la"}),
    ("bash", {"command": "git commit -m fix"}),
    ("bash", {"command": "git push origin main"}),
    ("bash", {"command": "rm -rf /"}),
    ("bash", {"command": "echo $(rm -rf /)"}),
    ("bash", {"command": "unknown-tool --x"}),
]


def main() -> None:
    try:
        parse_rule("bash(rm -rf", "deny")
    except RuleParseError as error:
        print("bad rule rejected:", type(error).__name__)
    print("good rule:", parse_rule("bash(ls *)", "allow").text)
    with tempfile.TemporaryDirectory() as workspace:
        rules = PermissionRules(CONFIG, workspace, persist=False)
        print("rule errors:", rules.errors)
        for tool, args in CALLS:
            verdict = rules.evaluate(tool, args, "local")
            print(f"{args['command']!r:28} -> {verdict.decision.value} ({verdict.source})")


if __name__ == "__main__":
    main()
