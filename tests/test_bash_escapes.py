# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
# Licensed under MIT License
"""Security step 7n: a terminal escape sequence in the arguments of an allowed command (printf / echo) asks, on every
OS and shell kind (the shell kind is forced to ``bash`` so the Windows run checks the POSIX path)."""

from __future__ import annotations

import pytest

from rex_tools.permissions import cmd_lists
from rex_tools.permissions.bash_policy import bash_verdict

ESCAPES = [
    r"printf '\033c'", r"printf '\e[?1049h'", r"echo -e '\x1b]52;c;aGk=\a'", r"printf '\e[32mok\e[0m\n'",
    r"printf '\u001b[2J'", r"printf '\U0000001b[2J'", r"printf $'\e[2J'", "printf '\x1b[2J'", r"printf '\E[2J'",
    r"printf '\X1B[2J'", r"printf '\0033c'", r"printf '\c[c'", "printf ']52;c;aGk='", r"echo -e '\33[2J'",
    r"echo hi; printf '\033c'",
]
HARMLESS = ["printf 'a\\n'", "echo hello", "ls src", "printf 'x'"]


@pytest.mark.parametrize("command", ESCAPES, ids=[c[:24] for c in ESCAPES])
def test_escape_asks(tmp_path, command):
    verdict = bash_verdict(command, "bash", cmd_lists.shipped(), str(tmp_path))
    assert verdict.decision in ("ask", "deny"), verdict
    assert verdict.decision == "ask" and not verdict.opaque, verdict


@pytest.mark.parametrize("command", HARMLESS)
def test_plain_text_is_not_an_escape(tmp_path, command):
    assert bash_verdict(command, "bash", cmd_lists.shipped(), str(tmp_path)).decision == "allow"
