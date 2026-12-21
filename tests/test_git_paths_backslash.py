# SPDX-License-Identifier: MIT
"""A backslash-spelled git control path is protected on POSIX too (there it is a literal name char)."""

import pytest

from rex_tools.permissions.git_paths import _forbidden


@pytest.mark.parametrize("path", ["/ws/.git\\hooks\\pre-commit", "/ws/.git\\config", "/ws/sub\\.gitmodules"])
def test_backslash_spelling_is_protected(path):
    assert _forbidden(path, "/ws", [], True)
