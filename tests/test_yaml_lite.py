# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""ai_runtime_rex.core.yaml_lite (the engine's copy of kikolib 0.2.1's yaml_lite): typed values and rejections.

The cases follow the original module's tests, which compared against PyYAML; here the expected values are written
out, so the test needs no PyYAML.
"""

from __future__ import annotations

import pytest

from ai_runtime_rex.core import yaml_lite
from ai_runtime_rex.core.yaml_lite import YamlError

CASES = [
    ("", None),
    ("# only comment\n", None),
    ("---\na: 1\nb: 2.5\nc: true\nd: null\ne: ~\nf:\ng: 'it''s'\nh: \"x\\ty\\u00e9\"\n",
     {"a": 1, "b": 2.5, "c": True, "d": None, "e": None, "f": None, "g": "it's", "h": "x\ty\u00e9"}),
    ("a: [1, two, 'three', [4, 5]]\nb: {x: 1, y: [a, b], z: }\n",
     {"a": [1, "two", "three", [4, 5]], "b": {"x": 1, "y": ["a", "b"], "z": None}}),
    ("- 1\n- a: 1\n  b: 2\n- - x\n  - y\n-\n  k: v\n- \n", [1, {"a": 1, "b": 2}, ["x", "y"], {"k": "v"}, None]),
    ("k:\n- a\n- b\nm:\n  - c\n", {"k": ["a", "b"], "m": ["c"]}),
    ("a:\n  b:\n    c: 1  # trailing\n  d: 'x # not comment'\n", {"a": {"b": {"c": 1}, "d": "x # not comment"}}),
    ("a: 0x1F\nb: 0755\nc: 1_000\nd: .5\ne: 1.5e+3\nh: yes\ni: Off\nj: 007x\n",
     {"a": 31, "b": 493, "c": 1000, "d": 0.5, "e": 1500.0, "h": True, "i": False, "j": "007x"}),
    ("url: https://a.b/c:d\nq: \"a: b\"\n'quoted key': 1\n\"d q\": 2\n3: three\n",
     {"url": "https://a.b/c:d", "q": "a: b", "quoted key": 1, "d q": 2, 3: "three"}),
    ("a: b#c\nd: don't # x\n", {"a": "b#c", "d": "don't"}),
    ("scalar\n", "scalar"),
    ("a:\r\n  b: 1\r\n", {"a": {"b": 1}}),
    ("a: -1\nb: +2\nc: -.5\n", {"a": -1, "b": 2, "c": "-.5"}),  # as PyYAML: a signed ".5" stays a string
]


@pytest.mark.parametrize("text,expected", CASES)
def test_values(text, expected):
    assert yaml_lite.load(text) == expected


def test_load_file(tmp_path):
    path = tmp_path / "c.yaml"
    path.write_text("llm:\n  model: m\n  temperature: 0.2\n", encoding="utf-8")
    assert yaml_lite.load_file(path) == {"llm": {"model": "m", "temperature": 0.2}}


@pytest.mark.parametrize("text,line", [
    ("a: &x 1\n", 1),
    ("a: *x\n", 1),
    ("a: !!str 1\n", 1),
    ("a: |\n  text\n", 1),
    ("a: >\n  text\n", 1),
    ("a: 1\n---\nb: 2\n", 2),
    ("a: 1\n...\n", 2),
    ("? a\n: b\n", 1),
    ("a: 1\n\tb: 2\n", 2),
    ("a:\n\tb: 2\n", 2),
    ("a: [1, 2\n", 1),
    ("a: 'open\n", 1),
    ("a: 1\n  b: 2\n", 2),
    ("a: b: c\n", 1),
    ("a: 1\nnokey\n", 2),
])
def test_unsupported_raises_with_line(text, line):
    with pytest.raises(YamlError) as ei:
        yaml_lite.load(text)
    assert ei.value.line == line
    assert f"line {line}" in str(ei.value)
