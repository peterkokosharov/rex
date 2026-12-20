# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License
"""The contract every ``Storage`` backend must pass, runnable without a test framework.

``factory`` is a callable without arguments that returns a NEW, EMPTY store (a fresh database or schema). Each
check gets its own store and closes it. With pytest::

    @pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
    def test_contract(check):
        check(lambda: open_storage("oracle://..."))

or all at once: ``run_contract(factory)``. A failed check raises ``AssertionError`` (also under ``python -O``).
"""

from __future__ import annotations

import functools
import threading
import time
from collections.abc import Callable
from typing import Any

from .base import Storage, StorageError

Factory = Callable[[], Storage]
NASTY = "'; DROP TABLE audit; -- \" \\ %_ ä中\U0001f600"


def _expect(condition: object, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def _raises(error: type[BaseException], call: Callable[[], object], message: str) -> None:
    try:
        call()
    except error:
        return
    except Exception as exc:  # noqa: BLE001 - reported as a contract failure
        raise AssertionError(f"{message}: raised {type(exc).__name__}, expected {error.__name__}") from exc
    raise AssertionError(f"{message}: nothing raised, expected {error.__name__}")


def _with_store(factory: Factory, body: Callable[[Storage], None]) -> None:
    store = factory()
    try:
        body(store)
    finally:
        store.close()


def check_is_storage(factory: Factory) -> None:
    def body(store: Storage) -> None:
        _expect(isinstance(store, Storage), f"{type(store).__name__} does not implement Storage")
        _expect(store.query_audit() == [], "a new store has audit events")
        _expect(store.spent("any", 0.0) == 0.0, "a new store has costs")
        _expect(store.load_session("none") is None, "a new store has sessions")
    _with_store(factory, body)


def check_audit_round_trip(factory: Factory) -> None:
    events = [{"kind": "a", "ts": 10.0, "session": "s1", "user": "u1", "n": 1, "nested": {"x": [1, 2.5, None]}},
              {"kind": "b", "ts": 5.0, "flag": True, "text": NASTY},
              {"kind": "a", "ts": 20.0, "session": "s2"}]

    def body(store: Storage) -> None:
        for event in events:
            store.append_audit(event)
        _expect(store.query_audit() == events, "audit events do not round-trip in append order (not ts order)")
        _expect([e["ts"] for e in store.query_audit(limit=2)] == [5.0, 20.0],
                "limit must give the newest N by append order, not by ts")
        store.append_audit({"kind": "now"})
        ts = store.query_audit(kind="now")[0]["ts"]
        _expect(isinstance(ts, float) and abs(ts - time.time()) < 300, f"default ts is not now: {ts!r}")
    _with_store(factory, body)


def check_audit_filters(factory: Factory) -> None:
    def body(store: Storage) -> None:
        for i, (kind, session, user) in enumerate([("a", "s1", "u1"), ("b", "s1", None), ("a", "s2", "u2"),
                                                   ("a", None, "u1")]):
            store.append_audit({"kind": kind, "ts": float(i), "session": session, "user": user, "i": i})

        def ids(**filters: Any) -> list[int]:
            return [e["i"] for e in store.query_audit(**filters)]
        _expect(ids(kind="a") == [0, 2, 3], "filter kind")
        _expect(ids(session="s1") == [0, 1], "filter session")
        _expect(ids(user="u1") == [0, 3], "filter user")
        _expect(ids(since=1.0) == [1, 2, 3] and ids(until=2.0) == [0, 1], "since is >=, until is <")
        _expect(ids(kind="a", since=1.0, until=3.0) == [2], "combined filters")
        _expect(ids(limit=2) == [2, 3] and ids(kind="a", limit=1) == [3], "limit = newest N, in append order")
        _expect(ids(limit=10) == [0, 1, 2, 3] and ids(session="s1", limit=1) == [1], "limit with filters")
        _expect(ids(kind="none") == [] and ids(kind=NASTY) == [], "no match")
        _raises(ValueError, lambda: store.query_audit(who="x"), "unknown filter")
        _raises(ValueError, lambda: store.query_audit(limit=0), "limit 0")
    _with_store(factory, body)


def check_audit_rejects_bad_events(factory: Factory) -> None:
    def body(store: Storage) -> None:
        _raises(ValueError, lambda: store.append_audit({"ts": 1.0}), "event without kind")
        _raises(ValueError, lambda: store.append_audit({"kind": ""}), "empty kind")
        _raises(ValueError, lambda: store.append_audit({"kind": "a", "x": object()}), "not JSON")
        _raises(ValueError, lambda: store.append_audit({"kind": "a", "x": float("nan")}), "NaN")
        _raises(ValueError, lambda: store.append_audit({"kind": "a", "ts": "yesterday"}), "ts not a number")
        _raises(ValueError, lambda: store.append_audit({"kind": "a", "session": 7}), "session not a string")
        _raises(TypeError, lambda: store.append_audit(["kind", "a"]), "not a mapping")  # type: ignore[arg-type]
        _expect(store.query_audit() == [], "a refused event was stored")
    _with_store(factory, body)


def check_records_are_copies(factory: Factory) -> None:
    def body(store: Storage) -> None:
        items = [1]
        store.append_audit({"kind": "a", "ts": 1.0, "list": items})
        items.append(2)
        got = store.query_audit()
        _expect(got[0]["list"] == [1], "the store kept a reference to the caller's event")
        got[0]["list"].append(3)
        _expect(store.query_audit()[0]["list"] == [1], "query results share state with the store")
        data = {"messages": [{"role": "user"}]}
        store.save_session("s", data)
        data["messages"].clear()
        _expect(store.load_session("s") == {"messages": [{"role": "user"}]}, "session kept a reference")
    _with_store(factory, body)


def check_costs(factory: Factory) -> None:
    def body(store: Storage) -> None:
        store.record_cost({"scope": "large", "usd": 0.5, "ts": 100.0, "model": "m1", "input_tokens": 10})
        store.record_cost({"scope": "large", "usd": 0.25, "ts": 200.0})
        store.record_cost({"scope": "small", "usd": 2.0, "ts": 150.0})
        store.record_cost({"scope": NASTY, "usd": 1.0, "ts": 150.0})
        store.record_cost({"scope": "large", "usd": 0, "ts": 300.0})
        _expect(store.spent("large", 0.0) == 0.75, "spent sums one scope")
        _expect(store.spent("large", 200.0) == 0.25, "since is inclusive")
        _expect(store.spent("large", 301.0) == 0.0, "nothing since")
        _expect(store.spent("small", 0.0) == 2.0 and store.spent(NASTY, 0.0) == 1.0, "scopes are separate")
        _expect(isinstance(store.spent("none", 0.0), float), "spent returns a float")
        store.record_cost({"scope": "now", "usd": 1.0})
        _expect(store.spent("now", time.time() - 300) == 1.0, "default cost ts is not now")
    _with_store(factory, body)


def check_costs_reject_bad_entries(factory: Factory) -> None:
    bad: list[dict[str, Any]] = [{"usd": 1.0}, {"scope": "", "usd": 1.0}, {"scope": "x"}, {"scope": "x", "usd": -0.1},
           {"scope": "x", "usd": float("inf")}, {"scope": "x", "usd": "1"}, {"scope": "x", "usd": True},
           {"scope": "x", "usd": 1.0, "extra": {1, 2}}]

    def body(store: Storage) -> None:
        for entry in bad:
            _raises(ValueError, functools.partial(store.record_cost, entry), f"bad cost entry {entry!r}")
        _raises(ValueError, lambda: store.spent("", 0.0), "empty scope")
        _expect(store.spent("x", 0.0) == 0.0, "a refused cost entry was stored")
    _with_store(factory, body)


def check_sessions(factory: Factory) -> None:
    def body(store: Storage) -> None:
        store.save_session("s1", {"title": NASTY, "turns": [1, 2], "meta": {"ok": True, "none": None}})
        store.save_session(NASTY, {"n": 1})
        _expect(store.load_session("s1") == {"title": NASTY, "turns": [1, 2], "meta": {"ok": True, "none": None}},
                "session does not round-trip")
        store.save_session("s1", {"title": "new"})
        _expect(store.load_session("s1") == {"title": "new"}, "save does not replace the session")
        _expect(store.load_session(NASTY) == {"n": 1} and store.load_session("s2") is None, "session ids")
        _raises(ValueError, lambda: store.save_session("", {}), "empty session id")
        _raises(ValueError, lambda: store.save_session("s", {"x": object()}), "session not JSON")
    _with_store(factory, body)


def check_migrate_is_idempotent(factory: Factory) -> None:
    def body(store: Storage) -> None:
        store.append_audit({"kind": "a", "ts": 1.0})
        store.record_cost({"scope": "x", "usd": 1.0, "ts": 1.0})
        store.migrate()
        store.migrate()
        _expect(len(store.query_audit()) == 1 and store.spent("x", 0.0) == 1.0, "migrate lost data")
    _with_store(factory, body)


def check_delete_session(factory: Factory) -> None:
    def body(store: Storage) -> None:
        store.save_session("s1", {"n": 1})
        store.save_session(NASTY, {"n": 2})
        _expect(store.delete_session("s1") is True, "delete of an existing session must return True")
        _expect(store.load_session("s1") is None, "deleted session still loads")
        _expect(store.delete_session("s1") is False, "delete of a missing session must return False")
        _expect(store.load_session(NASTY) == {"n": 2}, "delete removed another session")
        _raises(ValueError, lambda: store.delete_session(""), "empty session id")
        store.save_session("s1", {"n": 3})
        _expect(store.load_session("s1") == {"n": 3}, "a deleted session id cannot be saved again")
    _with_store(factory, body)


def check_context_manager(factory: Factory) -> None:
    store = factory()
    with store as entered:
        _expect(entered is store, "__enter__ must return the store itself")
        entered.append_audit({"kind": "a"})
    _raises(StorageError, store.query_audit, "leaving the with block must close the store")
    other = factory()
    try:
        with other:
            raise KeyError("boom")
    except KeyError:
        pass
    _raises(StorageError, other.query_audit, "an exception in the with block must still close the store")


def check_close(factory: Factory) -> None:
    store = factory()
    store.close()
    store.close()
    calls: tuple[tuple[str, Callable[[], object]], ...] = (
        ("append_audit", lambda: store.append_audit({"kind": "a"})),
        ("record_cost", lambda: store.record_cost({"scope": "x", "usd": 1.0})),
        ("save_session", lambda: store.save_session("s", {})), ("delete_session", lambda: store.delete_session("s")),
        ("migrate", store.migrate), ("query_audit", store.query_audit), ("spent", lambda: store.spent("x", 0.0)),
        ("load_session", lambda: store.load_session("s")))
    for name, call in calls:
        _raises(StorageError, call, f"{name} after close")


def check_threads(factory: Factory, threads: int = 8, per_thread: int = 50) -> None:
    def body(store: Storage) -> None:
        errors: list[BaseException] = []

        def work(n: int) -> None:
            try:
                for i in range(per_thread):
                    store.append_audit({"kind": "t", "session": f"t{n}", "i": i})
                    store.record_cost({"scope": "t", "usd": 0.25})
                    store.save_session(f"t{n}", {"i": i})
            except BaseException as exc:  # noqa: BLE001 - collected and reported below
                errors.append(exc)
        workers = [threading.Thread(target=work, args=(n,)) for n in range(threads)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        _expect(not errors, f"concurrent use failed: {errors[:1]!r}")
        _expect(len(store.query_audit(kind="t")) == threads * per_thread, "lost audit events under threads")
        _expect(store.spent("t", 0.0) == threads * per_thread * 0.25, "lost costs under threads")
        _expect([e["i"] for e in store.query_audit(session="t0")] == list(range(per_thread)), "order per thread")
        _expect(store.load_session("t0") == {"i": per_thread - 1}, "last session save lost")
    _with_store(factory, body)


CHECKS: tuple[Callable[[Factory], None], ...] = (
    check_is_storage, check_audit_round_trip, check_audit_filters, check_audit_rejects_bad_events,
    check_records_are_copies, check_costs, check_costs_reject_bad_entries, check_sessions, check_delete_session,
    check_migrate_is_idempotent, check_context_manager, check_close, check_threads,
)


def run_contract(factory: Factory) -> None:
    """Run every check in ``CHECKS``, each on a new store from ``factory``; the first failure raises."""
    for check in CHECKS:
        check(factory)
