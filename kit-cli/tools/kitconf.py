#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: openai/gpt-5-4
"""Kit config loader. KIT-OWNED. Reads kit-cli/kit.toml for phase constants."""
from __future__ import annotations
import os, tomllib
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
PROOF = CFG.get("proof", {})
PATHS = CFG.get("paths", {})

NAME = K["name"]
BRANCH = K["branch"]
START_SUBJECT = K["start_subject"]
START_PIN = K["start_pin"]
KIT_SHA256 = K["kit_sha256"]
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

PROOF_STEPS = tuple(PROOF.get("steps", []))
PROOF_BRANCHES = tuple(PROOF.get("branches", []))

OWNER = AUTH["owner"]
TESTS_TRAILER = AUTH["tests_trailer"]
CODE_TRAILER = AUTH["code_trailer"]

KIT_DIRS = tuple(PATHS.get("kit_dirs", []))
KIT_FILES = tuple(PATHS.get("kit_files", []))
FORBIDDEN = tuple(PATHS.get("forbidden", []))
TEST_DIRS = tuple(PATHS.get("test_dirs", []))
QUESTION_DIR = PATHS.get("question_dir", "kit-cli/questions/")
ASCII_ONLY = tuple(PATHS.get("ascii_only", []))

def step_id(n: int) -> str:
    return f"{STEP_PREFIX}{n:02d}"

def is_step(s: str) -> bool:
    import re
    return bool(re.fullmatch(STEP_RE, s))

def is_real_step(s: str) -> bool:
    if not is_step(s): return False
    n = int(s[len(STEP_PREFIX):])
    return STEP_RANGE_FIRST <= n <= STEP_RANGE_LAST

def is_proof_step(s: str) -> bool:
    return s in PROOF_STEPS

def gate_path(s: str) -> str:
    return f"{GATES_DIR}/{s.lower()}.sh"

def step_num(s: str) -> int:
    return int(s[len(STEP_PREFIX):])
