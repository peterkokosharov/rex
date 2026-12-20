# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Replay the recorded JSONL and ACP transcripts against today's engine (mock model, no network).

Any difference means the wire that front-ends and editors see has changed. Read README.md before re-recording.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import contract_wire as wire  # noqa: E402

NAMES = sorted(p.stem for p in wire.TRANSCRIPTS.glob("*.jsonl"))
REQUIRED = {"jsonl_chat_tool_allow", "jsonl_permission_deny", "jsonl_reset_and_model", "jsonl_stop",
            "jsonl_session_start", "jsonl_session_resume", "jsonl_session_continue", "jsonl_errors",
            "acp_prompt_tool_permission", "acp_cancel", "acp_errors"}


def test_all_required_transcripts_are_present():
    assert REQUIRED <= set(NAMES)


def test_transcripts_hold_no_machine_specifics():
    """No folders, user names or ports leak into a recorded file (the normaliser must have caught them)."""
    import os
    import re
    paths = [os.path.expanduser("~")]
    names = [n for n in (os.environ.get("USERNAME", ""), os.environ.get("USER", "")) if len(n) >= 4]
    for name in NAMES:
        text = (wire.TRANSCRIPTS / f"{name}.jsonl").read_text(encoding="utf-8")
        for needle in paths:
            assert needle.replace("\\", "\\\\") not in text and needle not in text, (name, needle)
        for user in names:
            assert not re.search(rf"\b{re.escape(user)}\b", text, re.IGNORECASE), (name, user)
        assert not re.search(r"127\.0\.0\.1:\d+", text), name
        assert not re.search(r"[A-Za-z]:\\\\", text), name


@pytest.mark.parametrize("name", NAMES)
def test_replay_matches_recording(name, tmp_path):
    box = wire.Sandbox(tmp_path)
    header, _ = wire.read_transcript(wire.TRANSCRIPTS / f"{name}.jsonl")
    if header.get("needs"):  # a session resumed from an earlier transcript in the same home and folder
        assert wire.replay(wire.TRANSCRIPTS / f"{header['needs']}.jsonl", box) == []
    diffs = wire.replay(wire.TRANSCRIPTS / f"{name}.jsonl", box)
    assert diffs == [], "\n".join(diffs)
