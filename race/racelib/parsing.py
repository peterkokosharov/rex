# SPDX-License-Identifier: MIT
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Reading the agents' answers: the plan, a review verdict, the final verdict, a runtime's answer text."""

from __future__ import annotations

import json
import re

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def parse_plan(text: str) -> list[tuple[int, str]]:
    heads = list(re.finditer(r"^#{1,6}\s*Step\s+(\d+)\b.*$", text, re.M | re.I))
    out = []
    for i, m in enumerate(heads):
        end = heads[i + 1].start() if i + 1 < len(heads) else len(text)
        out.append((int(m.group(1)), text[m.start():end].strip()[:4000]))
    return out


def parse_review(file_text: str, answer: str) -> tuple[str, str]:
    """(ACCEPT|REJECT, reason). The review file's first line wins; else a `VERDICT:` line in the reply."""
    first = file_text.strip().splitlines()[0].strip().strip("*# ") if file_text.strip() else ""
    if first.upper().startswith("ACCEPT"):
        return "ACCEPT", ""
    if first.upper().startswith("REJECT"):
        return "REJECT", first[6:].lstrip(" :-").strip() or "no reason given"
    found = re.findall(r"VERDICT:\**\s*(ACCEPT|REJECT)\s*:?\s*([^\n\"\\]*)", answer.replace("\\n", "\n"))
    if found:
        verdict, reason = found[-1]
        return verdict, reason.strip() if verdict == "REJECT" else ""
    return "REJECT", "the review gave no ACCEPT/REJECT verdict"


def parse_final(file_text: str, answer: str) -> str:
    first = file_text.strip().splitlines()[0].strip().strip("#* ").upper() if file_text.strip() else ""
    if first.startswith("NOT DONE"):
        return "NOT DONE"
    if first.startswith("DONE"):
        return "DONE"
    found = re.findall(r"FINAL:\**\s*(NOT DONE|DONE)", answer)
    return found[-1] if found else "NO VERDICT"


def answer_text(runtime: str, stdout: str) -> str:
    """The model's final answer from a runtime's stdout (claude/rex: JSON; goose: text after the banner)."""
    if runtime in ("claude", "rex"):
        key = "result" if runtime == "claude" else "response"
        for line in reversed(stdout.splitlines()):
            if not line.strip().startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if key in obj:
                return str(obj.get(key) or obj.get("error") or "")
        return stdout.strip()[-4000:]
    text = ANSI.sub("", stdout)
    return text.split("goose is ready", 1)[-1].strip() if "goose is ready" in text else text.strip()
