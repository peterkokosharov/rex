#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""The constants of the rex CLI kit, read from kit-cli/kit.toml. KIT-OWNED.

Every kit tool takes branch, step range, proof mode, trailers and kit paths from here, so a constant is written
once (kit-cli/kit.toml) and no model id appears in a kit tool. KIT = the kit copy this file belongs to; REPO = the
tree under test (env REX_REPO; default: the same checkout).

Command line (used by gate.sh and accept.sh, so the shell scripts decide nothing themselves):
  python3 -I kit-cli/tools/kitconf.py branch-check BRANCH STEP
      exit 0 and prints "BRANCH: OK <branch> <step>" when STEP may run (and be accepted) on BRANCH; else exit 1
      and prints "BRANCH: REFUSED <reason>".
  python3 -I kit-cli/tools/kitconf.py get SECTION KEY
      prints one value (a list is printed space-separated); exit 1 if it is missing.
Standard library only.
"""
from __future__ import annotations

import os
import re
import sys
import tomllib
from pathlib import Path

KIT = Path(__file__).resolve().parents[2]
REPO = Path(os.environ.get("REX_REPO") or KIT).resolve()
CFG_PATH = KIT / "kit-cli" / "kit.toml"


def load(path: Path = CFG_PATH) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


CFG = load()
K = CFG["kit"]
AUTH = CFG["authors"]
PROOF = CFG["proof"]
PATHS = CFG["paths"]

NAME = K["name"]
BRANCH = K["branch"]
START_SUBJECT = K["start_subject"]
START_PIN = K["start_pin"]
KIT_SHA256 = K["kit_sha256"]
KIT_TAG = K["kit_tag"]
STEPS_FILE = K["steps_file"]
BUDGETS_FILE = K["budgets_file"]
GATES_DIR = K["gates_dir"]
TOOLS_DIR = K["tools_dir"]
LIB_DIR = K["lib_dir"]
REVIEWS_DIR = K["reviews_dir"]
QUESTIONS_DIR = K["questions_dir"]
RUN_DIR = K["run_dir"]
STEP_PREFIX = K["step_prefix"]
STEP_RE = K["step_re"]
STEP_RANGE_FIRST = int(K["step_range_first"])
STEP_RANGE_LAST = int(K["step_range_last"])

PROOF_STEPS = tuple(PROOF["steps"])
PROOF_BRANCHES = tuple(PROOF["branches"])

OWNER = AUTH["owner"]
TESTS_TRAILER = AUTH["tests_trailer"]
CODE_TRAILER = AUTH["code_trailer"]
REVIEWER_TRAILERS = tuple(AUTH["reviewers"])
REVIEW_NOTES = tuple(AUTH["review_notes"])
KIT_TRAILER = AUTH["kit_trailer"]

KIT_DIRS = tuple(PATHS["kit_dirs"])
KIT_FILES = tuple(PATHS["kit_files"])
FORBIDDEN = tuple(PATHS["forbidden"])
TEST_DIRS = tuple(PATHS["test_dirs"])
QUESTION_DIR = PATHS["question_dir"]
ASCII_ONLY = tuple(PATHS["ascii_only"])

# trailer a commit of each kind must carry (exactly one id)
KIND_TRAILERS = {"tests": (TESTS_TRAILER,), "code": (CODE_TRAILER,), "review fix": (TESTS_TRAILER, CODE_TRAILER),
                 "question": (TESTS_TRAILER, CODE_TRAILER)}


def step_id(n: int) -> str:
    return f"{STEP_PREFIX}{n:02d}"


def is_step(s: str) -> bool:
    return bool(re.fullmatch(STEP_RE, s))


def step_num(s: str) -> int:
    return int(s[len(STEP_PREFIX):])


def is_real_step(s: str) -> bool:
    return is_step(s) and STEP_RANGE_FIRST <= step_num(s) <= STEP_RANGE_LAST


def is_proof_step(s: str) -> bool:
    return s in PROOF_STEPS


def gate_path(s: str) -> str:
    return f"{GATES_DIR}/{s.lower()}.sh"


def branch_verdict(branch: str, step: str) -> str:
    """'' if STEP may run (and be accepted) on BRANCH, else the reason it is refused."""
    if not is_step(step):
        return f"{step!r} is not a step id ({STEP_RE})"
    if branch in PROOF_BRANCHES:
        if not is_proof_step(step):
            return f"only proof steps ({' '.join(PROOF_STEPS)}) may run on proof branch {branch} (got {step})"
        return ""
    if is_proof_step(step):
        return f"proof step {step} is not allowed on branch {branch}"
    if branch != BRANCH:
        return f"the gate runs only on branch {BRANCH} (current: {branch})"
    if not is_real_step(step):
        return f"{step} is outside the step range {step_id(STEP_RANGE_FIRST)}-{step_id(STEP_RANGE_LAST)}"
    return ""


def _get(section: str, key: str) -> str:
    value = CFG[section][key]
    return " ".join(map(str, value)) if isinstance(value, list) else str(value)


def main(argv: list[str]) -> int:
    args = argv[1:]
    if len(args) == 3 and args[0] == "branch-check":
        why = branch_verdict(args[1], args[2])
        print(f"BRANCH: REFUSED {why}" if why else f"BRANCH: OK {args[1]} {args[2]}")
        return 1 if why else 0
    if len(args) == 3 and args[0] == "get":
        try:
            print(_get(args[1], args[2]))
        except KeyError:
            print(f"kitconf: no [{args[1]}] {args[2]} in {CFG_PATH}")
            return 1
        return 0
    print("usage: kitconf.py branch-check BRANCH STEP | get SECTION KEY")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
