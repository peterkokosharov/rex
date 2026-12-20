# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""A task file: Markdown with an optional TOML front-matter block between two `---` lines.

The front matter is for the harness only (how to check the result independently); the agents get the body only.

    ---
    setup = "python -m venv /tmp/v && /tmp/v/bin/pip install -q django"   # optional, runs once in a fresh box
    test = ". /tmp/v/bin/activate && python manage.py test"              # exit code 0 = pass
    count_regex = 'Ran (\\d+) tests?'                                      # group 1 = number of tests
    min_tests = 15                                                        # fewer tests than this = failed
    timeout_min = 15
    ---
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

FRONT = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n?", re.S)


@dataclass
class Task:
    body: str
    setup: str = ""
    test: str = ""
    count_regex: str = ""
    min_tests: int = 0
    timeout_min: float = 15


def split(text: str) -> tuple[dict, str]:
    """(front matter table, body). No front matter: ({}, text)."""
    match = FRONT.match(text)
    if not match:
        return {}, text
    return tomllib.loads(match.group(1)), text[match.end():]


def parse(text: str) -> Task:
    meta, body = split(text)
    return Task(body=body.lstrip("\n"), setup=str(meta.get("setup", "")), test=str(meta.get("test", "")),
                count_regex=str(meta.get("count_regex", "")), min_tests=int(meta.get("min_tests", 0)),
                timeout_min=float(meta.get("timeout_min", 15)))


def load(path: Path) -> Task:
    return parse(path.read_text(encoding="utf-8"))
