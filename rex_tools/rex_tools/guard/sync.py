# SPDX-License-Identifier: MIT

# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5, claude-opus-5-6, claude-sonnet-5-6
# Licensed under MIT License

"""One guard copy session: copy in at start, sync back, clean up (design 2026-12-01, sections 2 to 4).

``CopySession.sync`` is the only way container work reaches the host: list (container) -> check every name and
kind -> fetch the clean entries as staged bytes -> hold what needs approval -> apply with the host checks of
``copyapply`` -> tell the container what was dealt with (``ws.ack``). A file that is held, changed during the fetch
or over a limit is not acknowledged and shows up again at the next sync. Last, ``copypull`` takes the files that
changed only on the host into the copy.
"""

from __future__ import annotations

import difflib
import shutil
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .changeset import READ_ONLY, Classified, Entry, Fetched, classify, fetch_files, parse_entries
from .copyclean import prune_sessions
from .copyend import announce_kept, free_names, kept_message, kept_volumes, mark_kept, set_aside, unmark
from .copyapply import ApplyContext, apply_change, file_sha256, host_is_case_insensitive, save_copy
from .copyin import CopySettings, HostState, check_read_only, git_dirs, plan_copy, write_copy_tar
from .copynames import case_collisions
from .copypull import pull
from .copyreview import GitDriven, git_driven, review_reason
from .copyvol import CopyError, create_volume, fill_volume, remove_volume, sweep_stale

Approver = Callable[[str, str, str], bool]  # (kind "held" | "big" | "bulk", title, detail) -> yes
_SHOW = 20
_DIFF_LINES = 60


@dataclass
class SyncReport:
    """What one sync did, for the user."""

    applied: list[str] = field(default_factory=list)
    identical: int = 0
    held: list[tuple[str, str]] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    refused: list[tuple[str, str]] = field(default_factory=list)
    retry: list[tuple[str, str]] = field(default_factory=list)
    pulled: list[str] = field(default_factory=list)  # host changes taken into the copy
    notes: list[str] = field(default_factory=list)
    last: bool = False  # the sync at the end of the session: nothing is tried again
    unsaved: list[str] = field(default_factory=list)  # last sync: neither on the host nor saved; keeps the volume

    @property
    def empty(self) -> bool:
        return not (self.applied or self.held or self.conflicts or self.refused or self.retry or self.pulled
                    or self.notes)

    def format(self) -> str:
        if self.empty:
            return "copy sync: nothing changed"
        lines = [f"copy sync: {len(self.applied)} applied, {len(self.held)} held, {len(self.conflicts)} conflict(s), "
                 f"{len(self.refused)} refused, {len(self.retry)} to retry"]
        self._section(lines, "applied", [(p, "") for p in self.applied])
        self._section(lines, "HELD, NOT applied" if self.last else "HELD (not applied, needs your yes)", self.held)
        self._section(lines, "CONFLICT (host file kept)", self.conflicts)
        self._section(lines, "REFUSED", self.refused)
        self._section(lines, "NOT written to the host" if self.last else "retry at the next sync", self.retry)
        self._section(lines, "taken from the host into the copy", [(p, "") for p in self.pulled])
        lines.extend(f"  note: {n}" for n in self.notes)
        return "\n".join(lines)

    @staticmethod
    def _section(lines: list[str], title: str, items: list[tuple[str, str]]) -> None:
        for path, why in items[:_SHOW]:
            safe = path.encode("ascii", "backslashreplace").decode()
            lines.append(f"  {title}: {safe}" + (f" - {why}" if why else ""))
        if len(items) > _SHOW:
            lines.append(f"  {title}: ... and {len(items) - _SHOW} more")


def _diff_text(host: Path, staged: Path | None, size: int) -> str:
    if staged is None:
        return "(deletion)"
    try:
        new = staged.read_text(encoding="utf-8").splitlines()
        old = host.read_text(encoding="utf-8").splitlines() if host.is_file() else []
    except (UnicodeDecodeError, OSError):
        return f"(binary or unreadable, {size} bytes)"
    diff = list(difflib.unified_diff(old, new, "host", "container", lineterm="", n=1))
    shown = "\n".join(diff[:_DIFF_LINES])
    return shown + (f"\n... {len(diff) - _DIFF_LINES} more lines" if len(diff) > _DIFF_LINES else "")


class CopySession:
    """The volume, the host baseline and the sync of one rex session."""

    def __init__(self, engine: str, workspace: Path, settings: CopySettings, state_dir: Path) -> None:
        self.engine = engine
        self.workspace = Path(workspace)
        self.settings = settings
        self.state_dir = Path(state_dir)
        self.volume, self.state_volume = free_names(self.state_dir)  # the state one is not mounted under /workspace
        self.seeded = False  # True once the first container wrote the manifest
        self.image = ""
        self.baseline: dict[str, HostState] = {}
        self.copy_seconds = 0.0
        self.files_copied = 0
        self.bytes_copied = 0
        self.notes: list[str] = []
        self.held_dirs: set[Path] = set()
        self._lock = threading.Lock()
        self._driven = GitDriven()
        self._gitdirs: list[Path] = []
        self._insensitive = False
        self._told: set[tuple[str, str, str, int]] = set()  # refused read-only changes already listed

    def prepare(self, image: str) -> None:
        """Sweep old volumes, check the limits, create the volume and fill it. Raises CopyError."""
        started = time.monotonic()
        self.image = image
        check_read_only(self.workspace, self.settings)
        sweep_stale(self.engine, kept=kept_volumes(self.state_dir))
        announce_kept(self.engine, image, self.state_dir)
        prune_sessions(self.state_dir.parent, self.state_dir, self.settings.keep_sessions, self.settings.keep_days)
        plan = plan_copy(self.workspace, self.settings)
        create_volume(self.engine, self.volume)
        try:
            create_volume(self.engine, self.state_volume)
            fill_volume(self.engine, image, self.volume,
                        lambda stream: write_copy_tar(self.workspace, plan, stream, self.baseline,
                                                      self.settings.timeout), self.settings.timeout)
        except BaseException:
            remove_volume(self.engine, self.volume)
            remove_volume(self.engine, self.state_volume)
            raise
        self.files_copied, self.bytes_copied, self.notes = len(self.baseline), plan.total_bytes, plan.notes
        self._driven = git_driven(self.workspace)
        self._gitdirs = git_dirs(self.workspace)
        self._insensitive = host_is_case_insensitive(self.workspace)
        self.copy_seconds = time.monotonic() - started
        for note in plan.notes:
            sys.stderr.write(f"ai-rex: {note}\n")

    def sync(self, client: Any, approve: Approver | None = None, dry: bool = False, last: bool = False) -> SyncReport:
        """Bring the container's changes to the host (see the module text). Never raises for a bad entry."""
        with self._lock:
            report = SyncReport(last=last)
            begin = getattr(approve, "begin", None)
            if callable(begin):
                begin()  # an "all" answer of the last sync does not carry over
            entries = parse_entries(client.ws_changes(self.settings.sync_max_file_bytes))
            todo = classify(entries, self.settings)
            if dry:
                return self._dry(todo, report)
            left: list[Entry] = []  # not to be applied: the last sync saves them
            acks = self._take_refused(todo, report, left)
            fetch = self._with_approved_big(todo, approve, report, left)
            if not self._bulk_ok(todo, fetch, approve, report):
                self._ack(client, acks)
                if last:
                    report.notes.append("nothing of this sync was applied")
                    set_aside(self, client, fetch + left, todo.deletes, report, (fetch_files, save_copy))
                return report
            self._land(client, todo, fetch, approve, report, acks)
            if last:  # the volume goes: nothing is taken into it any more
                set_aside(self, client, left, [], report, (fetch_files, save_copy))
                return report
            try:
                report.pulled = pull(self, client, {e.path for e in entries})
            except Exception as e:  # the way back worked; only the copy stays older
                report.notes.append(f"host changes were not taken into the copy: {e}")
            return report

    def _take_refused(self, todo: Classified, report: SyncReport, left: list[Entry]) -> list[Entry]:
        """The refused entries to acknowledge. A read-only change is not one while the copy differs from the host: it
        stays visible, in full the first time and as a count after that."""
        acks, still = [], 0
        for entry, why in todo.refused:
            key = (entry.path, entry.op, entry.sha256, entry.size)
            if why != READ_ONLY:
                acks.append(entry)
            elif self._on_host(entry):
                acks.append(entry)
                continue
            if why == READ_ONLY and report.last:
                left.append(entry)
            if why == READ_ONLY and key in self._told:
                still += 1
                continue
            self._told.add(key)
            report.refused.append((entry.path, why))
        if still:
            report.notes.append(f"{still} change(s) to read-only paths are still only in the copy, not on the host")
        return acks

    def _on_host(self, entry: Entry) -> bool:
        try:
            return entry.op != "del" and file_sha256(self.workspace / entry.path) == entry.sha256
        except OSError:
            return False

    def _dry(self, todo: Classified, report: SyncReport) -> SyncReport:
        for entry, why in todo.refused:
            report.refused.append((entry.path, why))
        for entry in todo.fetch + todo.deletes + todo.big:
            reason = review_reason(entry.path, self._driven)
            if reason or entry in todo.big:
                report.held.append((entry.path, reason or "larger than sync_max_file_bytes"))
            else:
                report.applied.append(f"{entry.path} ({entry.op})")
        report.notes.append("dry run: nothing was fetched or written")
        return report

    def _with_approved_big(self, todo: Classified, approve: Approver | None, report: SyncReport,
                           left: list[Entry]) -> list[Entry]:
        fetch = list(todo.fetch)
        for entry in todo.big:
            if approve is not None and approve("big", f"{entry.path} is {entry.size} bytes (limit "
                                               f"{self.settings.sync_max_file_bytes})", "no preview"):
                fetch.append(entry)
            else:
                report.held.append((entry.path, f"{entry.size} bytes, above the per-file limit"))
                left.append(entry)
        return fetch

    def _bulk_ok(self, todo: Classified, fetch: list[Entry], approve: Approver | None, report: SyncReport) -> bool:
        total = sum(e.size for e in fetch)
        deletes = len(todo.deletes)
        limit = max(self.settings.sync_max_deletes, len(self.baseline) // 5)
        reasons = []
        if total > self.settings.sync_max_bytes:
            reasons.append(f"{total} bytes (limit {self.settings.sync_max_bytes})")
        if deletes > limit:
            reasons.append(f"{deletes} deletions (limit {limit})")
        if not reasons:
            return True
        title = "large sync: " + ", ".join(reasons)
        if approve is not None and approve("bulk", title, ""):
            return True
        report.held.append(("(whole sync)", title))
        return False

    def _land(self, client: Any, todo: Classified, fetch: list[Entry], approve: Approver | None,
              report: SyncReport, acks: list[Entry]) -> None:
        stage = Path(tempfile.mkdtemp(prefix="stage-", dir=self._ensure_dir()))
        try:
            fetched = fetch_files(self.engine, client.container_name, fetch, stage, self.settings.timeout)
            ctx = ApplyContext(self.workspace, self.baseline, self._gitdirs, self._dir("conflicts"),
                               self._insensitive)
            wanted = fetch + todo.deletes
            clashes = case_collisions([e.path for e in wanted]) if self._insensitive else {}
            for entry in wanted:
                try:
                    self._one(ctx, entry, fetched, approve, report, acks, clashes)
                except OSError as e:  # e.g. the held copy cannot be saved: the other files still count
                    report.retry.append((entry.path, str(e)))
                    if report.last and entry.op != "del":
                        report.unsaved.append(entry.path)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        try:
            self._ack(client, acks)
        except Exception as e:  # the files have landed: the report must not be lost
            report.notes.append(f"the container was not told what landed, so it is listed again: {e}")

    def _one(self, ctx: ApplyContext, e: Entry, fetched: Fetched, approve: Approver | None, report: SyncReport,
             acks: list[Entry], clashes: dict[str, str]) -> None:
        problem = fetched.problems.get(e.path) if e.op != "del" else None
        if problem:
            if report.last:  # there is no next sync to promise
                problem = problem.removesuffix("; it comes with the next sync")
                report.unsaved.append(e.path)
            report.retry.append((e.path, problem))
            return
        if e.path in clashes:
            report.refused.append((e.path, f"differs only in letter case from {clashes[e.path]} in this sync"))
            acks.append(e)
            return
        staged = fetched.staged.get(e.path)
        if not self._cleared(ctx, e, staged, approve, report):
            return
        status = apply_change(ctx, e, staged, bool(fetched.modes.get(e.path, 0) & 0o111))
        if report.last and status.startswith("retry") and staged is not None:  # the volume goes: keep the content
            status += f"; container version saved at {save_copy(self._dir('conflicts'), e.path, staged)}"
        self._file_status(e, status, report, acks)

    def _cleared(self, ctx: ApplyContext, e: Entry, staged: Path | None, approve: Approver | None,
                 report: SyncReport) -> bool:
        reason = review_reason(e.path, self._driven)
        if reason is None:
            return True
        detail = _diff_text(ctx.workspace / e.path, staged, e.size)
        if approve is not None and approve("held", f"{e.path}: {reason}", detail):
            return True
        where = ""
        if staged is not None:
            where = f"; copy saved at {save_copy(self._dir('held'), e.path, staged)}"
        report.held.append((e.path, reason + where))
        return False

    @staticmethod
    def _file_status(e: Entry, status: str, report: SyncReport, acks: list[Entry]) -> None:
        if status.startswith("retry"):  # not acknowledged: it comes again
            report.retry.append((e.path, status.partition(": ")[2]))
            return
        if status == "identical":
            report.identical += 1
        elif status.startswith("conflict"):
            report.conflicts.append((e.path, status.partition(": ")[2]))
        elif status.startswith("refused"):
            report.refused.append((e.path, status.partition(": ")[2]))
        else:
            report.applied.append(e.path)
        acks.append(e)

    def _ack(self, client: Any, acks: list[Entry]) -> None:
        if acks:
            client.ws_ack([e.as_ack() for e in acks])

    def _ensure_dir(self) -> Path:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        return self.state_dir

    def _dir(self, name: str) -> Path:
        path = self._ensure_dir() / name
        self.held_dirs.add(path)
        return path

    def close(self, client: Any, approve: Approver | None = None) -> SyncReport | None:
        """Last sync, stop the guard, remove the volume. Held files and conflict copies stay under ``state_dir``.
        While anything is unsaved (a failed or interrupted sync too) the volume is kept, see ``copyend``."""
        report, done = None, False
        marked = mark_kept(self.state_dir, self.volume)  # first: whatever ends this, the sweep leaves the volume
        try:
            try:
                report = self.sync(client, approve, last=True)
                done = not report.unsaved
            except Exception as e:
                sys.stderr.write(f"ai-rex: the last copy sync failed ({e})\n")
            client.stop()
        finally:
            if not done:
                why = "the last sync did not finish" if report is None else f"{len(report.unsaved)} file(s) unsaved"
                sys.stderr.write(kept_message(self.engine, self.image, self.state_dir, self.volume, why))
                if not marked:
                    sys.stderr.write("ai-rex: the mark could not be written: copy the files out before the next start\n")
        if not done:
            return report
        unmark(self.state_dir, self.volume)
        for _ in range(5):  # the container may still be going away
            if remove_volume(self.engine, self.volume) & remove_volume(self.engine, self.state_volume):
                break
            time.sleep(1)
        return report

    def saved_paths(self) -> list[Path]:
        """Folders under the state dir that hold held or conflicting container versions."""
        return [p for p in sorted(self.held_dirs) if p.is_dir() and any(p.iterdir())]
