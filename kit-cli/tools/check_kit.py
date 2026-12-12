#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
"""Check that the rex CLI kit is unchanged and that the history follows the hand-off rules. KIT-OWNED.

What and why (same as the kiko lib kit this is adapted from, through the rexlib kit): an implementer once measured
against limits it had set itself, once claimed "verified" for checks that never ran and once committed under
another name. So the kit (steps, rules, budgets, kit.toml, gate runner, checkers, CI workflow) is a set of paths
nobody but the kit writer may change, and the history must show who did what. A red-team then hid a kit edit
behind an executor commit named "KIT: rex-cli start": so the range to judge is NEVER found by a subject.
Constants (branch, step range, trailers, tag pattern, kit paths) come from kit-cli/kit.toml through kitconf.py.

Two modes:
  executor (every gate runs it; a guide for the implementer, NOT evidence):
    python3 -I kit-cli/tools/check_kit.py [--base SHA]
    1. every file under a kit path is listed in kit-cli/KIT.sha256 (of the kit copy running this file) with that
       sha256 (CRLF read as LF), nothing unlisted exists there;
    2. the range: the start commit is the child of the sha pinned in kit-cli/KIT_START (written by --freeze-start)
       whose subject is exactly "KIT: rex-cli start"; the base is --base SHA if given (CI passes the trusted
       rex-cli-kit-* tag), else the newest annotated tag rex-cli-kit-* on HEAD's history at or after the start
       (each KIT: commit is tagged; only the owner pushes such tags), else the start. The base must be the start
       or a descendant of it and its subject must start with "KIT:"; every KIT: commit from the start to the base
       carries exactly one trailer "AI-Models: <kit_trailer>" (kit.toml; reviewer mode: KIT_BASE too) and holds only
       kit-cli/ and .github/workflows/rex-cli-kit.yml (plan 4.3). Before the
       kit is started (K2), KIT_START holds the word "not-started": then only check 1 runs and the last line says so;
    3. no commit after the base touches a kit path (compared case-insensitively) or a non-ASCII path below
       kit-cli/ or tests/cli/; every commit there: author AND committer = OWNER, no merges, no "KIT:" subject,
       subject "CNN: tests|code|review fix|question ..." or "CNN: review - <reviewer>" (kit.toml) with NN in the
       step range (a proof step only on a proof branch), or "docs: <what>" (no step id; only docs/ but not
       docs/reviews/; one known trailer), exactly one trailer "AI-Models: <id>" of the commit's kind (tests =
       tests_trailer, code = code_trailer, review fix / question = either, review = the id of that note's reviewer,
       the first note also the tests writer's), docs/reviews/ only in a review commit, gate-script edits only as
       allowed, files by kind (tests: only tests/cli/, kit-cli/support/, kit-cli/data/, kit-cli/gates/ and at
       least one file; question: only kit-cli/questions/;
       review: only docs/reviews/CNN-<reviewer>.md; code: nothing in the test folders), a review fix names a
       finding id written in docs/reviews/CNN-*.md at that commit.
  reviewer (trust anchor; the reviewer keeps KIT_BASE outside the executor's repo and runs THE KIT_BASE COPY):
    mkdir TRUSTED && git -C REPO archive KIT_BASE kit-cli | tar -x -C TRUSTED   (all of kit-cli/ at KIT_BASE:
    this file reads kitconf.py and kit.toml of its own copy)
    python3 -I TRUSTED/kit-cli/tools/check_kit.py --reviewer KIT_BASE --repo REPO [--head REF]
    checks KIT_BASE is an ancestor of HEAD; NO commit in KIT_BASE..HEAD touches a kit path (git log per commit plus
    a case-insensitive file check, so a kit edit that a later commit reverts is still RED); the end-to-end diff of
    the kit paths is empty; every commit as in 3. Only this mode prints which CI runs must exist (statuses are
    judged here, never from executor output).
Kit writer only, after a reviewed kit change:  python3 -I kit-cli/tools/check_kit.py --update
Kit writer only, at a step's ACCEPT (freeze the files the step added):
    python3 -I kit-cli/tools/check_kit.py --freeze kit-cli/gates/c01.sh tests/cli/...
Kit writer only, right before the "KIT: rex-cli start" commit:  python3 -I kit-cli/tools/check_kit.py --freeze-start
    writes kit-cli/KIT_START (= HEAD, the commit the start commit is made on) and freezes every tracked file under
    tests/cli/, kit-cli/support/, kit-cli/data/ (not kit-cli/gates/, not conftest.py, which N17/G2 guard instead).
Last line: "KIT: OK ..." or "KIT: CHANGED"; exit 0 / 1. Standard library only. Env REX_REPO = the tree under test
(gate.sh sets it when a trusted kit copy checks another checkout); default: the checkout holding this file.
"""
import hashlib
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from kitconf import (KIT as KIT_ROOT, REPO, START_PIN, START_SUBJECT, KIT_SHA256 as LIST, KIT_TAG,  # noqa: E402
                     STEP_PREFIX, OWNER, TESTS_TRAILER, REVIEWER_TRAILERS, KIND_TRAILERS, KIT_TRAILER, KIT_DIRS,
                     KIT_FILES as _KIT_FILES_BASE, FORBIDDEN, TEST_DIRS, QUESTION_DIR, ASCII_ONLY, GATES_DIR,
                     REVIEWS_DIR, REVIEW_NOTES, PROOF_BRANCHES, is_real_step, is_proof_step)

NOT_STARTED = "not-started"                       # KIT_START before K2 pins the real start
START_FREEZE_NOT = (f"{GATES_DIR}/",)
SUBJECT_RE = re.compile(rf"^{STEP_PREFIX}(\d\d): (tests|code|review fix|review|question)( |$)")
REVIEW_RE = re.compile(rf"^{STEP_PREFIX}(\d\d): review - ({'|'.join(map(re.escape, REVIEW_NOTES))})$")
# the trailer of each note: its own reviewer's id (kit.toml: review_notes[i] <-> reviewers[i]); the tests writer
# may write the first note only (plan section 3 fallback: Ultra writes the tests, Super the Nemotron note)
NOTE_TRAILERS = {n: (t,) + ((TESTS_TRAILER,) if i == 0 else ()) for i, (n, t) in
                 enumerate(zip(REVIEW_NOTES, REVIEWER_TRAILERS))}
DOCS_RE = re.compile(rf"^docs: (?!.*\b{STEP_PREFIX}\d\d\b)\S")   # plan 4.3: docs only, no step id in the subject
KIT_COMMIT_FILES = ("kit-cli/", ".github/workflows/rex-cli-kit.yml")       # plan 4.3: what a KIT: commit may hold
FINDING_RE = re.compile(rf"\b(?!{STEP_PREFIX}\d\d\b)[A-Z][A-Z0-9]{{0,3}}-?\d+\b")
GATE_RE = re.compile(rf"^{re.escape(GATES_DIR)}/{STEP_PREFIX.lower()}(\d\d)\.sh$", re.I)
KIT_FILES = tuple(_KIT_FILES_BASE)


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
    """Git pathspecs (repo root) of everything kit-owned."""
    return sorted(set(KIT_DIRS) | set(KIT_FILES) | set(FORBIDDEN) | set(listed))


def kit_hit(name: str, specs: list[str]) -> bool:
    """True if a repo path is (below) a kit path, compared casefolded (Tests/ = tests/ on a case-insensitive disk)."""
    n = name.casefold()
    return any(n == s.casefold() or n.startswith(s.casefold().rstrip("/") + "/") for s in specs)


def path_problems(name: str) -> list[str]:
    """Non-ASCII names below the ascii_only folders of kit.toml (look-alike letters) are refused."""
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
    """(base, problems): --base if given, else the newest kit tag at/after start on head's history, else start."""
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
            for name in _git("ls-tree", "-r", "--name-only", sha, "--", f"{REVIEWS_DIR}/", repo=repo).split():
                if re.fullmatch(rf"{re.escape(REVIEWS_DIR)}/{STEP_PREFIX}{m.group(1)}-[A-Za-z0-9_-]+\.md", name):
                    reviews[name] = _git("show", f"{sha}:{name}", repo=repo)
        rows.append({"sha": sha, "parents": parents.split(), "author": author, "committer": committer,
                     "subject": subject, "trailers": [t.strip() for t in trailers.split(",") if t.strip()],
                     "files": files, "reviews": reviews})
    return rows


def check_commits(commits: list[dict], tests_seen: set[str], specs: list[str] | None = None,
                  proof: bool = False) -> list[str]:
    """Rules for executor commits (HANDOFF.md 2). tests_seen: steps with an earlier tests commit; proof: the branch
    is a proof branch (kit.toml [proof]), where only proof steps may appear."""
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
        if c["subject"].startswith("docs:"):
            bad += _docs_commit(tag, c)
            continue
        m = SUBJECT_RE.match(c["subject"])
        if not m:
            bad.append(f"subject {tag}: must be 'CNN: tests|code|review fix|question ...' or 'CNN: review - <reviewer>'")
            continue
        step, kind = m.group(1), m.group(2)
        bad += _step_and_trailer(tag, f"{STEP_PREFIX}{step}", kind, c, proof)
        if kind == "review":
            bad += _review_note(tag, c)
            continue
        bad += [f"files {tag}: only a 'C{step}: review - <reviewer>' commit may touch {REVIEWS_DIR}/: {f}"
                for f in c["files"] if f.casefold().startswith(REVIEWS_DIR.casefold() + "/")]
        if kind == "tests":
            tests_seen.add(step)
        if kind == "code" and step not in tests_seen:
            bad.append(f"order {tag}: 'C{step}: code' before any 'C{step}: tests' commit")
        for f in c["files"]:
            g = GATE_RE.match(f)
            if g and not (g.group(1) == step and kind in ("tests", "review fix")):
                bad.append(f"gate edit {tag}: {f} may change only in 'C{g.group(1)}: tests' or "
                           f"'C{g.group(1)}: review fix'")
        bad += _kind_files(tag, kind, c["files"])
        if kind == "review fix":
            bad += _review_fix(tag, step, c["subject"], c.get("reviews", {}))
    return bad


def _step_and_trailer(tag: str, step: str, kind: str, c: dict, proof: bool) -> list[str]:
    """The step id is a real step (or, on a proof branch only, a proof step); one trailer, the one of the kind."""
    bad = []
    if proof and not is_proof_step(step):
        bad.append(f"step {tag}: only proof steps may be committed on a proof branch")
    elif not proof and not is_real_step(step):
        bad.append(f"step {tag}: {step} is not a step of this kit (step range in kit-cli/kit.toml)")
    note = REVIEW_RE.match(c["subject"])
    allowed = (NOTE_TRAILERS[note.group(2)] if note else ()) if kind == "review" else KIND_TRAILERS[kind]
    if len(c["trailers"]) != 1 or c["trailers"][0] not in allowed:
        bad.append(f"trailer {tag}: needs exactly one 'AI-Models: <id>' with id in {list(allowed)}, "
                   f"found {c['trailers']}")
    return bad


def _review_note(tag: str, c: dict) -> list[str]:
    """'CNN: review - <reviewer>' adds or changes only docs/reviews/CNN-<reviewer>.md."""
    m = REVIEW_RE.match(c["subject"])
    if not m:
        return [f"subject {tag}: a review is 'CNN: review - <reviewer>', reviewer one of {list(REVIEW_NOTES)}"]
    want = f"{REVIEWS_DIR}/{STEP_PREFIX}{m.group(1)}-{m.group(2)}.md"
    if c["files"] != [want]:
        return [f"files {tag}: a review commit holds only {want}, found {c['files']}"]
    return []


def _docs_commit(tag: str, c: dict) -> list[str]:
    """'docs: <what>' (plan 4.3): at least one file, all below docs/ but not the review notes; no step id in the
    subject; exactly one trailer of a known writer (kit, tests, code or a reviewer)."""
    bad = [] if DOCS_RE.match(c["subject"]) else [f"subject {tag}: 'docs: <what>' without a step id"]
    known = {KIT_TRAILER, TESTS_TRAILER, *KIND_TRAILERS["code"], *REVIEWER_TRAILERS}
    if len(c["trailers"]) != 1 or c["trailers"][0] not in known:
        bad.append(f"trailer {tag}: needs exactly one 'AI-Models: <id>' of a known writer, found {c['trailers']}")
    bad += [f"files {tag}: a docs commit may touch only docs/ (not {REVIEWS_DIR}/): {f}" for f in c["files"]
            if not f.startswith("docs/") or f.casefold().startswith(REVIEWS_DIR.casefold() + "/")]
    return bad + ([] if c["files"] else [f"files {tag}: an empty docs commit"])


def _review_fix(tag: str, step: str, subject: str, reviews: dict[str, str]) -> list[str]:
    """A review fix answers a reviewer finding: docs/reviews/CNN-*.md exists and the subject names one of its ids."""
    if not reviews:
        return [f"review fix {tag}: no {REVIEWS_DIR}/{STEP_PREFIX}{step}-<reviewer>.md at this commit (a gate-red "
                f"code commit is fixed with another '{STEP_PREFIX}{step}: code' commit)"]
    ids = set(FINDING_RE.findall(subject.split(":", 1)[1]))
    if not any(re.search(rf"\b{re.escape(i)}\b", text) for i in ids for text in reviews.values()):
        return [f"review fix {tag}: the subject names no finding id of {', '.join(sorted(reviews))}"]
    return []


def _kind_files(tag: str, kind: str, files: list[str]) -> list[str]:
    """L2: tests commits only touch test folders, question commits only kit-cli/questions/, code commits no tests."""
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
            plan.append(f"CI: {c['sha'][:12]} C{m.group(1)} {m.group(2):<10} -> rex-cli-kit run must be {what}")
    if plan:
        plan.append("CI: gh run list --workflow rex-cli-kit.yml --branch rex-cli --limit 100 "
                    "--json headSha,conclusion,url   (a commit without a run = REJECT)")
    return plan


def _show(repo: Path, rev: str, name: str) -> str | None:
    out = subprocess.run(["git", "show", f"{rev}:{name}"], cwd=repo, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    return out.stdout if out.returncode == 0 else None


def _history(repo: Path, rows: list[tuple[str, str]], base: str, head: str, proof: bool = False) -> list[str]:
    specs = pathspecs([n for _, n in rows])
    log = _git("log", "--format=%h %s", "--no-renames", f"{base}..{head}", "--", *specs, repo=repo)
    bad = [f"commit touches a kit path (even if reverted later): {ln}" for ln in log.splitlines() if ln]
    return bad + check_commits(_commits(repo, f"{base}..{head}"), _tests_before(repo, base), specs, proof)


def kit_trailers(repo: Path, rng: str) -> list[str]:
    """Every KIT: commit of rng (the start commit up to the base, or KIT_BASE alone) carries exactly one trailer,
    'AI-Models: <kit_trailer>' of kit.toml: the kit writer's, never an implementer's (8e0f532, ffea626)."""
    fmt = "%H%x1f%s%x1f%(trailers:key=AI-Models,valueonly,separator=%x2c)%x1e"
    bad = []
    for rec in _git("log", f"--format={fmt}", rng, repo=repo).split("\x1e"):
        if rec.strip("\n"):
            sha, subject, trailers = rec.strip("\n").split("\x1f")
            found = [t.strip() for t in trailers.split(",") if t.strip()]
            if subject.startswith("KIT:") and found != [KIT_TRAILER]:
                bad.append(f"trailer {sha[:10]} '{subject[:60]}': a KIT: commit needs exactly 'AI-Models: "
                           f"{KIT_TRAILER}' (kit.toml kit_trailer), found {found}")
            if subject.startswith("KIT:"):
                files = _git("diff-tree", "--no-commit-id", "--name-only", "-r", "--root", "--no-renames", "-z", sha,
                             repo=repo).split("\0")
                bad += [f"files {sha[:10]} '{subject[:60]}': a KIT: commit may hold only kit-cli/ and "
                        f"{KIT_COMMIT_FILES[1]} (plan 4.3): {f}" for f in files
                        if f and not (f.startswith(KIT_COMMIT_FILES[0]) or f == KIT_COMMIT_FILES[1])]
    return bad


def started() -> bool:
    """False while kit-cli/KIT_START (kit copy) holds the word NOT_STARTED (before K2 pins the real start)."""
    pin_file = KIT_ROOT / START_PIN
    return not (pin_file.is_file() and pin_file.read_text(encoding="utf-8").strip() == NOT_STARTED)


def _check_history(rows: list[tuple[str, str]], given: str) -> list[str]:
    try:
        pin_file = KIT_ROOT / START_PIN
        if not pin_file.is_file():
            return [f"{START_PIN} missing: the kit writer has not started rex-cli (--freeze-start)"]
        start = find_start(REPO, "HEAD", pin_file.read_text(encoding="utf-8").strip())
        if not start:
            return [f"no '{START_SUBJECT}' commit as the child of the commit pinned in {START_PIN}"]
        base, bad = find_base(REPO, "HEAD", start, given)
        bad += kit_trailers(REPO, f"{start}^..{base}")
        proof = _git("rev-parse", "--abbrev-ref", "HEAD").strip() in PROOF_BRANCHES
        return bad + _history(REPO, rows, base, "HEAD", proof)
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
        bad += kit_trailers(repo, f"{base}^..{base}") + _history(repo, rows, base, head)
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
    print(f"KIT: list rewritten ({n} files); commit it with a subject starting 'KIT:' and tag it rex-cli-kit-<sha12>")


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
    """Pin HEAD in kit-cli/KIT_START, then freeze it and every pre-existing test file (not gates, not conftest.py)."""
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
    on = started()
    bad = _check_disk(rows) + (_check_history(rows, args[1] if args else "") if on else [])
    for line in bad:
        print(f"RED: kit {line}")
    note = "" if on else f"; {START_PIN} = {NOT_STARTED}: history rules start with the kit start (K2)"
    print("KIT: CHANGED" if bad else f"KIT: OK (executor mode, {len(rows)} files; a guide, not evidence{note})")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
