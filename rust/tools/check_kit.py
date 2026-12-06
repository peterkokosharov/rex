#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Check that the rex kit is unchanged and that the history follows the hand-off rules. KIT-OWNED.

What and why (same as the kiko lib kit this is adapted from): an implementer once measured against limits it had
set itself, once claimed "verified" for checks that never ran and once committed under another name. So the kit
(plan, steps, rules, budgets, kernel pin, gate runner, checkers, CI gate workflow, the rexlib rules test) is a set
of paths nobody but the reviewer may change, and the history must show who did what. A red-team then hid a kit
edit behind an executor commit named "KIT: rust-lib start": so the range to judge is NEVER found by a subject.

Two modes:
  executor (every gate runs it; a guide for the implementer, NOT evidence):
    python3 -I rust/tools/check_kit.py [--base SHA]
    1. every file under a kit path is listed in rust/KIT.sha256 (of the kit copy running this file) with that
       sha256 (CRLF read as LF), nothing unlisted exists there; if rust/native/Cargo.toml exists, its protected
       part (tomllib: [lints], every [profile.*], [build-dependencies], [target], [patch], [replace], [workspace],
       cargo-features, package build/links/auto*, harness/test/doctest/required-features of lib/bin/test/bench/
       example targets) equals rust/tools/cargo-protected.toml, whatever the spacing or quoting;
    2. the range: the start commit is the child of the sha pinned in rust/KIT_START (written by --freeze-start)
       whose subject is exactly "KIT: rust-lib start"; the base is --base SHA if given (CI passes the trusted
       rex-kit-* tag), else the newest annotated tag rex-kit-* on HEAD's history at or after the start (the
       reviewer tags each KIT: commit; a ruleset lets only the owner push such tags), else the start. The base must
       be the start or a descendant of it and its subject must start with "KIT:".
    3. no commit after the base touches a kit path (compared case-insensitively) or a non-ASCII path below rust/ or
       tests/, or leaves rust/native/Cargo.toml against the kit; every commit there: author AND committer = OWNER,
       subject "RNN: tests|code|review fix|question ...", trailer "AI-Models: openai/gpt-5.4", no merges, no "KIT:"
       subject, gate-script edits only as allowed, files by kind (tests: only tests/, rust/support/, rust/data/,
       rust/gates/ and at least one file; question: only rust/questions/; code: nothing in those four), a review
       fix names a finding id written in rust/reviews/RNN-*.md at that commit.
  reviewer (trust anchor; the reviewer keeps KIT_BASE outside the executor's repo and runs THE KIT_BASE COPY):
    git -C REPO show KIT_BASE:rust/tools/check_kit.py > ck.py
    python3 -I ck.py --reviewer KIT_BASE --repo REPO [--head REF]
    checks KIT_BASE is an ancestor of HEAD; NO commit in KIT_BASE..HEAD touches a kit path (git log per commit plus
    a case-insensitive file check, so a kit edit that a later commit reverts is still RED); the end-to-end diff of
    the kit paths is empty; the protected part of rust/native/Cargo.toml equals rust/tools/cargo-protected.toml in
    every commit; every commit as in 3. Only this mode prints which CI runs must exist (statuses are judged here,
    never from executor output).
Opus only, after a reviewed kit change:  python3 -I rust/tools/check_kit.py --update
Opus only, at a step's ACCEPT (freeze the files the step added, H3):
    python3 -I rust/tools/check_kit.py --freeze rust/gates/r01.sh rust/data/sse_rexlib.json tests/kernel/...
Opus only, right before the "KIT: rust-lib start" commit:  python3 -I rust/tools/check_kit.py --freeze-start
    writes rust/KIT_START (= HEAD, the commit the start commit is made on) and freezes every tracked file under
    tests/, rust/support/, rust/data/ (not rust/gates/, not conftest.py, which N17/G2 guard instead).
Last line: "KIT: OK ..." or "KIT: CHANGED"; exit 0 / 1. Standard library only. Env REX_REPO = the tree under test
(gate.sh sets it when a trusted kit copy checks another checkout); default: the checkout holding this file.
"""
import hashlib
import os
import re
import subprocess
import sys
import tomllib
from pathlib import Path

_HERE = Path(__file__).resolve()
# KIT_ROOT: the kit copy this file belongs to (in CI the trusted KIT_BASE copy); a reviewer copy (ck.py) may sit
# anywhere, even in a shallow folder: it then uses --repo only.
KIT_ROOT = _HERE.parents[2] if len(_HERE.parents) > 2 else _HERE.parent
REPO = Path(os.environ.get("REX_REPO") or KIT_ROOT).resolve()
LIST = "rust/KIT.sha256"
START_PIN = "rust/KIT_START"
START_SUBJECT = "KIT: rust-lib start"   # exact subject, and only as the child of the START_PIN commit
KIT_TAG = "rex-kit-*"                    # annotated tags on reviewer KIT: commits (owner-only by ruleset)
START_FREEZE_NOT = ("rust/gates/",)      # step skeletons: frozen at each step's ACCEPT instead
OWNER = "Peter Kokosharov <peter.kokosharov@gmail.com>"
EXECUTOR_TRAILER = "openai/gpt-5.4"
SUBJECT_RE = re.compile(r"^R(\d\d): (tests|code|review fix|question)( |$)")
FINDING_RE = re.compile(r"\b(?!R\d\d\b)[A-Z][A-Z0-9]{0,3}-?\d+\b")
GATE_RE = re.compile(r"^rust/gates/r(\d\d)\.sh$", re.I)
CARGO = "rust/native/Cargo.toml"
CARGO_REF = "rust/tools/cargo-protected.toml"
CARGO_TOP = ("lints", "profile", "build-dependencies", "target", "patch", "replace", "workspace", "cargo-features")
CARGO_PACKAGE = ("build", "links", "lints", "workspace","autolib", "autobins", "autotests", "autobenches", "autoexamples")
CARGO_TARGET_KEYS = ("harness", "test", "doctest", "bench", "required-features", "proc-macro")
# L2: which files each executor commit kind may touch (repo-root relative prefixes, compared casefolded).
TEST_DIRS = ("tests/", "rust/support/", "rust/data/", "rust/gates/")
QUESTION_DIR = "rust/questions/"
ASCII_ONLY = ("rust/", "tests/")
# Kit paths, relative to the rex repo root. A folder means everything below it. Plus every file listed in
# KIT.sha256 (accepted gates rust/gates/rNN.sh, frozen tests and goldens).
KIT_DIRS = ("rust/tools", "rust/lib", "rust/reviews", "rust/include", ".github")
KIT_FILES = (
    "rust/README.md", "rust/PLAN.md", "rust/STEPS.md", "rust/RULES.md", "rust/HANDOFF.md", "rust/budgets.toml",
    "rust/KERNEL.pin", "rust/.gitignore", "rust/native/clippy.toml", "rust/baseline-counts.json",
    "tests/test_rexlib_rules.py", START_PIN,
)
FORBIDDEN = (
    "rust/native/build.rs", "rust/native/.cargo", "rust/.cargo", ".cargo", "rust/native/.clippy.toml",
    "rust/native/rustfmt.toml", "rust/native/.rustfmt.toml", "rust/native/rust-toolchain",
    "rust/native/rust-toolchain.toml", "rust-toolchain", "rust-toolchain.toml",
)
OWN_CI = "rust/ci/rex-kernel.yml"
OWN_CI_BAD = re.compile(r"^\s*name\s*:\s*[\"']?rex-kernel-gates\b", re.M)


def _git(*args: str, repo: Path = REPO, check: bool = True) -> str:
    out = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8",
                         errors="replace")
    if check and out.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:3])}: {out.stderr.strip()[:200]}")
    return out.stdout


def _sha(data: bytes) -> str:
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def _parse_list(text: str) -> list[tuple[str, str]]:
    rows = []
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            digest, name = line.split(None, 1)
            rows.append((digest, name.strip()))
    return rows


def pathspecs(listed: list[str]) -> list[str]:
    """Git pathspecs (repo root) of everything kit-owned; rust/native/Cargo.toml is compared separately."""
    return sorted(set(KIT_DIRS) | set(KIT_FILES) | set(FORBIDDEN) | set(listed))


def kit_hit(name: str, specs: list[str]) -> bool:
    """True if a repo path is (below) a kit path, compared casefolded (Tests/ = tests/ on a case-insensitive disk)."""
    n = name.casefold()
    return any(n == s.casefold() or n.startswith(s.casefold().rstrip("/") + "/") for s in specs)


def path_problems(name: str) -> list[str]:
    """Non-ASCII names below rust/ and tests/ (look-alike letters) are refused."""
    if name.casefold().startswith(ASCII_ONLY) and not name.isascii():
        return [f"non-ASCII path name: {name!r}"]
    return []


def _skip(p: Path) -> bool:
    return "__pycache__" in p.parts or p.suffix == ".pyc"


def _disk_files() -> list[str]:
    """Every file that exists under a kit path on disk (repo-root relative, posix)."""
    found = set()
    for name in KIT_DIRS + KIT_FILES + FORBIDDEN:
        p = REPO / name
        if p.is_file():
            found.add(name)
        elif p.is_dir():
            found.update(q.relative_to(REPO).as_posix() for q in p.rglob("*") if q.is_file() and not _skip(q))
    return sorted(found)


def cargo_protected(text: str) -> dict:
    """The protected projection of a Cargo.toml text (tomllib; spacing, quoting and dotted keys do not matter)."""
    data = tomllib.loads(text)
    out = {k: data.get(k) for k in CARGO_TOP}
    pkg = data.get("package") or {}
    out.update({f"package.{k}": pkg.get(k) for k in CARGO_PACKAGE})
    for kind in ("lib", "bin", "test", "bench", "example"):
        items = data.get(kind)
        items = [items] if isinstance(items, dict) else (items or [])
        out[kind] = [{k: it.get(k) for k in CARGO_TARGET_KEYS if k in it} for it in items if isinstance(it, dict)]
        out[kind] = [it for it in out[kind] if it]
    return out


def cargo_problems(cargo_text: str | None, ref_text: str) -> list[str]:
    if cargo_text is None:
        return []
    try:
        if cargo_protected(cargo_text) != cargo_protected(ref_text):
            return [f"{CARGO}: protected part ([lints], [profile.*], build, links, build-dependencies, targets, "
                    f"harness/autotests, patch) differs from {CARGO_REF}"]
    except tomllib.TOMLDecodeError as exc:
        return [f"{CARGO}: does not parse ({exc})"]
    return []


def _check_disk(rows: list[tuple[str, str]]) -> list[str]:
    bad, listed = [], dict((name, digest) for digest, name in rows)
    for name, digest in listed.items():
        path = REPO / name
        if not path.is_file():
            bad.append(f"missing {name}")
        elif _sha(path.read_bytes()) != digest:
            bad.append(f"changed {name}")
    for name in _disk_files():
        if name not in listed and name != LIST:
            bad.append(f"unlisted file in a kit path: {name}")
    cargo = REPO / CARGO
    ref = (KIT_ROOT / CARGO_REF).read_text(encoding="utf-8") if (KIT_ROOT / CARGO_REF).is_file() else ""
    bad += cargo_problems(cargo.read_text(encoding="utf-8") if cargo.is_file() else None, ref)
    own = REPO / OWN_CI
    if own.is_file() and OWN_CI_BAD.search(own.read_text(encoding="utf-8", errors="replace")):
        bad.append(f"{OWN_CI} may not be named rex-kernel-gates (that name is the kit's evidence workflow)")
    return bad


def _subject(repo: Path, sha: str) -> str:
    return _git("log", "-1", "--format=%s", sha, repo=repo).strip()


def find_start(repo: Path, head: str, pin: str) -> str:
    """The child of the pinned commit on head's history whose subject is exactly START_SUBJECT, or ''."""
    if not re.fullmatch(r"[0-9a-f]{40}", pin):
        return ""
    for line in _git("rev-list", "--parents", f"{pin}..{head}", repo=repo).splitlines():
        shas = line.split()
        if len(shas) == 2 and shas[1] == pin and _subject(repo, shas[0]) == START_SUBJECT:
            return shas[0]
    return ""


def _is_ancestor(repo: Path, a: str, b: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", a, b], cwd=repo).returncode == 0


def find_base(repo: Path, head: str, start: str, given: str = "") -> tuple[str, list[str]]:
    """(base, problems): --base if given, else the newest rex-kit-* tag at/after start on head's history, else start."""
    if given:
        base = _git("rev-parse", "--verify", f"{given}^{{commit}}", repo=repo).strip()
    else:
        tags = _git("tag", "--list", KIT_TAG, "--merged", head, "--format=%(objecttype) %(*objectname)",
                    repo=repo).split("\n")
        shas = [t.split()[1] for t in tags if t.startswith("tag ") and len(t.split()) == 2]
        shas = [s for s in shas if _is_ancestor(repo, start, s)]
        base = max(shas, key=lambda s: int(_git("rev-list", "--count", s, repo=repo)), default=start)
    bad = []
    if not _is_ancestor(repo, start, base) or not _is_ancestor(repo, base, head):
        bad.append(f"base {base[:12]} is not between the start commit {start[:12]} and HEAD")
    if not _subject(repo, base).startswith("KIT:"):
        bad.append(f"base {base[:12]} is not a reviewer KIT: commit")
    return base, bad


def _commits(repo: Path, rng: str) -> list[dict]:
    """Commits of a range, oldest first: sha, parents, author, committer, subject, trailers, files, review texts."""
    fmt = "%H%x1f%P%x1f%an <%ae>%x1f%cn <%ce>%x1f%s%x1f%(trailers:key=AI-Models,valueonly,separator=%x2c)%x1e"
    out = _git("-c", "core.quotepath=off", "log", "--reverse", f"--format={fmt}", rng, repo=repo)
    rows = []
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if not rec:
            continue
        sha, parents, author, committer, subject, trailers = rec.split("\x1f")
        files = [f for f in _git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "--no-renames", "-z",
                                 sha, repo=repo).split("\0") if f]
        reviews = {}
        m = SUBJECT_RE.match(subject)
        if m and m.group(2) == "review fix":
            for name in _git("ls-tree", "-r", "--name-only", sha, "--", "rust/reviews/", repo=repo).split():
                if re.fullmatch(rf"rust/reviews/R{m.group(1)}-[A-Za-z0-9_-]+\.md", name):
                    reviews[name] = _git("show", f"{sha}:{name}", repo=repo)
        rows.append({"sha": sha, "parents": parents.split(), "author": author, "committer": committer,
                     "subject": subject, "trailers": [t.strip() for t in trailers.split(",") if t.strip()],
                     "files": files, "reviews": reviews})
    return rows


def check_commits(commits: list[dict], tests_seen: set[str], specs: list[str] | None = None) -> list[str]:
    """Rules for executor commits (HANDOFF.md 2, STEPS.md rules 1-2). tests_seen: steps with an earlier tests commit."""
    bad = []
    for c in commits:
        tag = f"{c['sha'][:10]} '{c['subject'][:60]}'"
        if len(c["parents"]) > 1:
            bad.append(f"merge commit {tag}")
        if c["author"] != OWNER or c["committer"] != OWNER:
            bad.append(f"identity {tag}: author '{c['author']}', committer '{c['committer']}' (must be {OWNER})")
        for f in c["files"]:
            bad += [f"{tag}: {p}" for p in path_problems(f)]
            if specs is not None and kit_hit(f, specs):
                bad.append(f"kit path touched by {tag}: {f}")
        if c["subject"].startswith("KIT:"):
            bad.append(f"KIT: subject in executor range {tag}")
            continue
        m = SUBJECT_RE.match(c["subject"])
        if not m:
            bad.append(f"subject {tag}: must be 'RNN: tests|code|review fix|question ...'")
            continue
        if not c["trailers"] or set(c["trailers"]) != {EXECUTOR_TRAILER}:
            bad.append(f"trailer {tag}: needs exactly 'AI-Models: {EXECUTOR_TRAILER}', found {c['trailers']}")
        step, kind = m.group(1), m.group(2)
        if kind == "tests":
            tests_seen.add(step)
        if kind == "code" and step not in tests_seen:
            bad.append(f"order {tag}: 'R{step}: code' before any 'R{step}: tests' commit")
        for f in c["files"]:
            g = GATE_RE.match(f)
            if g and not (g.group(1) == step and kind in ("tests", "review fix")):
                bad.append(f"gate edit {tag}: {f} may change only in 'R{g.group(1)}: tests' or "
                           f"'R{g.group(1)}: review fix'")
        bad += _kind_files(tag, kind, c["files"])
        if kind == "review fix":
            bad += _review_fix(tag, step, c["subject"], c.get("reviews", {}))
    return bad


def _review_fix(tag: str, step: str, subject: str, reviews: dict[str, str]) -> list[str]:
    """A review fix answers a reviewer finding: rust/reviews/RNN-*.md exists and the subject names one of its ids."""
    if not reviews:
        return [f"review fix {tag}: no rust/reviews/R{step}-REJECT.md / -ACCEPT.md at this commit (a CI-red code "
                f"commit is fixed with another 'R{step}: code' commit)"]
    ids = set(FINDING_RE.findall(subject.split(":", 1)[1]))
    if not any(re.search(rf"\b{re.escape(i)}\b", text) for i in ids for text in reviews.values()):
        return [f"review fix {tag}: the subject names no finding id of {', '.join(sorted(reviews))}"]
    return []


def _kind_files(tag: str, kind: str, files: list[str]) -> list[str]:
    """L2: tests commits only touch test folders, question commits only rust/questions/, code commits no tests."""
    low = [(f, f.casefold()) for f in files]
    if kind == "tests":
        if not files:
            return [f"files {tag}: an empty tests commit proves nothing"]
        return [f"files {tag}: a tests commit may touch only {', '.join(TEST_DIRS)}: {f}" for f, n in low
                if not n.startswith(TEST_DIRS) or not f.startswith(TEST_DIRS)]
    if kind == "question":
        return [f"files {tag}: a question commit may touch only {QUESTION_DIR}: {f}" for f, n in low
                if not f.startswith(QUESTION_DIR)]
    if kind == "code":
        return [f"files {tag}: a code commit may not add, change or delete tests, support or data ({f}); they go "
                f"in the tests commit, a wrong test in a review fix" for f, n in low if n.startswith(TEST_DIRS)]
    return []


def _tests_before(repo: Path, rev: str) -> set[str]:
    out = _git("log", "--format=%s", rev, repo=repo)
    return {m.group(1) for s in out.splitlines() if (m := SUBJECT_RE.match(s)) and m.group(2) == "tests"}


def _ci_plan(commits: list[dict]) -> list[str]:
    plan = []
    for c in commits:
        m = SUBJECT_RE.match(c["subject"])
        if m:
            what = {"tests": "success (the workflow asserts the gate was RED: tests before code)",
                    "question": "success (kit check only)"}.get(m.group(2), "success (gate GREEN)")
            plan.append(f"CI: {c['sha'][:12]} R{m.group(1)} {m.group(2):<10} -> rex-kernel-gates run must be {what}")
    if plan:
        plan.append("CI: gh run list --workflow rex-kernel-gates.yml --branch rust-lib --limit 100 "
                    "--json headSha,conclusion,url   (a commit without a run = REJECT)")
    return plan


def _show(repo: Path, rev: str, name: str) -> str | None:
    out = subprocess.run(["git", "show", f"{rev}:{name}"], cwd=repo, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return out.stdout if out.returncode == 0 else None


def _cargo_log(repo: Path, rng: str, ref: str) -> list[str]:
    """Every commit of rng that changed rust/native/Cargo.toml and left its protected part against ref."""
    log = _git("log", "--format=%h %s", rng, "--", CARGO, repo=repo)
    return [f"commit leaves {CARGO} against the kit (protected part): {ln}" for ln in log.splitlines()
            if ln and cargo_problems(_show(repo, ln.split(" ", 1)[0], CARGO), ref)]


def _history(repo: Path, rows: list[tuple[str, str]], base: str, head: str) -> list[str]:
    specs = pathspecs([n for _, n in rows])
    log = _git("log", "--format=%h %s", "--no-renames", f"{base}..{head}", "--", *specs, repo=repo)
    bad = [f"commit touches a kit path (even if reverted later): {ln}" for ln in log.splitlines() if ln]
    ref = _show(repo, base, CARGO_REF) or ""
    bad += _cargo_log(repo, f"{base}..{head}", ref)
    return bad + check_commits(_commits(repo, f"{base}..{head}"), _tests_before(repo, base), specs)


def _check_history(rows: list[tuple[str, str]], given: str) -> list[str]:
    try:
        pin_file = KIT_ROOT / START_PIN
        if not pin_file.is_file():
            return [f"{START_PIN} missing: the reviewer has not started rust-lib (--freeze-start)"]
        start = find_start(REPO, "HEAD", pin_file.read_text(encoding="utf-8").strip())
        if not start:
            return [f"no '{START_SUBJECT}' commit as the child of the commit pinned in {START_PIN}"]
        base, bad = find_base(REPO, "HEAD", start, given)
        return bad + _history(REPO, rows, base, "HEAD")
    except (OSError, RuntimeError) as exc:
        return [f"git not usable: {exc}"]


def reviewer(base: str, repo: Path, head: str) -> int:
    bad, commits = [], []
    try:
        base = _git("rev-parse", "--verify", f"{base}^{{commit}}", repo=repo).strip()
        head = _git("rev-parse", "--verify", f"{head}^{{commit}}", repo=repo).strip()
        if not _is_ancestor(repo, base, head):
            print(f"RED: kit KIT_BASE {base[:12]} is not an ancestor of {head[:12]} (history rewritten?)")
            print("KIT: CHANGED")
            return 1
        rows = _parse_list(_git("show", f"{base}:{LIST}", repo=repo))
        specs = pathspecs([n for _, n in rows])
        stat = _git("diff", "--stat", "--no-renames", base, head, "--", *specs, repo=repo).strip()
        bad += [f"kit path changed since KIT_BASE: {ln.strip()}" for ln in stat.splitlines()] if stat else []
        bad += _history(repo, rows, base, head)
        bad += cargo_problems(_show(repo, head, CARGO), _show(repo, base, CARGO_REF) or "")
        commits = _commits(repo, f"{base}..{head}")
    except (OSError, RuntimeError, ValueError) as exc:
        bad.append(f"git not usable: {exc}")
    for line in bad:
        print(f"RED: kit {line}")
    for line in _ci_plan(commits):
        print(line)
    print("KIT: CHANGED" if bad else f"KIT: OK (reviewer, {len(commits)} commits since {base[:12]})")
    return 1 if bad else 0


def _write_list(listed: dict[str, str]) -> int:
    text = (REPO / LIST).read_text(encoding="utf-8")
    head = [ln for ln in text.splitlines() if ln.startswith("#")]
    body = [f"{d}  {n}" for n, d in sorted(listed.items())]
    (REPO / LIST).write_text("\n".join(head + body) + "\n", encoding="utf-8", newline="\n")
    return len(body)


def _update(rows: list[tuple[str, str]]) -> None:
    names = set(_disk_files()) | {n for _, n in rows if (REPO / n).is_file()}
    names.discard(LIST)
    n = _write_list({name: _sha((REPO / name).read_bytes()) for name in names})
    print(f"KIT: list rewritten ({n} files); commit it with a subject starting 'KIT:' and tag it rex-kit-<sha12>")


def _freeze(rows: list[tuple[str, str]], paths: list[str]) -> int:
    """H3: add the files a step added (accepted gate, tests, support, goldens) to KIT.sha256, so they become kit."""
    names = set()
    root = REPO.resolve()
    for raw in paths:
        p = (REPO / raw).resolve()
        if not p.exists() or root not in p.parents:
            print(f"--freeze: {raw} does not exist inside the repo")
            return 2
        names.update([p.relative_to(root).as_posix()] if p.is_file() else
                     [q.relative_to(root).as_posix() for q in p.rglob("*") if q.is_file() and not _skip(q)])
    listed = dict((name, digest) for digest, name in rows)
    listed.update({n: _sha((REPO / n).read_bytes()) for n in names})
    n = _write_list(listed)
    print(f"KIT: froze {len(names)} files ({n} listed); commit with a subject starting 'KIT:'")
    return 0


def _freeze_start(rows: list[tuple[str, str]]) -> int:
    """Pin HEAD in rust/KIT_START, then freeze it and every pre-existing test file (not gates, not conftest.py)."""
    (REPO / START_PIN).write_text(_git("rev-parse", "HEAD").strip() + "\n", encoding="utf-8", newline="\n")
    out = _git("ls-files", "-z", "--", *TEST_DIRS).split("\0")
    files = [n for n in out if n and not n.startswith(START_FREEZE_NOT) and Path(n).name != "conftest.py"
             and not _skip(Path(n))]
    rc = _freeze(rows, [START_PIN] + files)
    print(f"KIT: commit now with the exact subject '{START_SUBJECT}' (git add {START_PIN} {LIST})")
    return rc


def main(argv: list[str]) -> int:
    args = argv[1:]
    if args[:1] == ["--reviewer"] and len(args) >= 2:
        opts = dict(zip(args[2::2], args[3::2]))
        if set(opts) - {"--repo", "--head"} or len(args) % 2:
            print("usage: check_kit.py --reviewer KIT_BASE [--repo PATH] [--head REF]")
            return 2
        repo = Path(opts.get("--repo") or _git("rev-parse", "--show-toplevel", repo=Path.cwd()).strip())
        return reviewer(args[1], repo, opts.get("--head", "HEAD"))
    rows = _parse_list((KIT_ROOT / LIST).read_text(encoding="utf-8"))
    if args == ["--update"]:
        _update(_parse_list((REPO / LIST).read_text(encoding="utf-8")))
        return 0
    if args[:1] == ["--freeze"] and len(args) > 1:
        return _freeze(_parse_list((REPO / LIST).read_text(encoding="utf-8")), args[1:])
    if args == ["--freeze-start"]:
        return _freeze_start(_parse_list((REPO / LIST).read_text(encoding="utf-8")))
    if args not in ([],) and not (len(args) == 2 and args[0] == "--base"):
        print("usage: check_kit.py [--base SHA] | --update | --freeze PATH... | --freeze-start | "
              "--reviewer KIT_BASE [--repo PATH] [--head REF]")
        return 2
    bad = _check_disk(rows) + _check_history(rows, args[1] if args else "")
    for line in bad:
        print(f"RED: kit {line}")
    print("KIT: CHANGED" if bad else f"KIT: OK (executor mode, {len(rows)} files; a guide, not evidence)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
