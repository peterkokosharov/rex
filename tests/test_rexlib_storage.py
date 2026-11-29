# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-opus-5-5
# Licensed under MIT License

"""``rexlib.storage`` (rexlib design R11, step DB1): the backend contract on SQLite (memory and file), URLs, the
factory table, schema versions, file permissions and sharing one file between stores."""

from __future__ import annotations

import os
import sqlite3
import stat
import sys
import threading
from pathlib import Path

import pytest

import rexlib
from rexlib.storage import BACKENDS, SCHEMA_VERSION, SqliteStorage, Storage, StorageError, open_storage
from rexlib.storage.contract import CHECKS, run_contract
from rexlib.storage.sqlite import path_from_url


def _url(path: Path) -> str:
    return "sqlite:///" + path.as_posix().lstrip("/") if os.name == "nt" else "sqlite:///" + str(path)


@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
def test_contract_memory(check):
    check(lambda: open_storage("sqlite://:memory:"))


@pytest.mark.parametrize("check", CHECKS, ids=lambda c: c.__name__)
def test_contract_file(check, tmp_path):
    counter = iter(range(1000))
    check(lambda: open_storage(_url(tmp_path / f"db{next(counter)}.db")))


def test_run_contract_reports_a_broken_backend():
    class Forgetful(SqliteStorage):
        def spent(self, scope, since):
            return 0.0
    with pytest.raises(AssertionError, match="spent sums one scope"):
        run_contract(Forgetful)


def test_public_names():
    assert rexlib.Storage is Storage and rexlib.SqliteStorage is SqliteStorage
    assert rexlib.open_storage is open_storage


def test_url_forms(tmp_path):
    assert path_from_url("sqlite://:memory:") == ":memory:" == path_from_url("sqlite:///:memory:")
    assert path_from_url("SQLITE:///~/.rex/rex.db") == str(Path("~/.rex/rex.db").expanduser())
    assert Path(path_from_url(_url(tmp_path / "x.db"))) == tmp_path / "x.db"
    for bad in ("sqlite://", "sqlite:///", "sqlite:///relative/x.db", "sqlite:x.db", "postgres:///x"):
        with pytest.raises(ValueError, match=r"sqlite:////abs/path\.db, sqlite:///C:/path\.db, sqlite:///~/"):
            path_from_url(bad)
    for bad in ("sqlite:///~/x.db?mode=ro", "sqlite:///~/x.db#frag", "sqlite://:memory:?cache=shared"):
        with pytest.raises(ValueError, match="'\\?' or '#'"):
            path_from_url(bad)


def test_sqlite_storage_refuses_relative_paths():
    for bad in ("rex.db", "sub/rex.db", Path("rex.db")):
        with pytest.raises(ValueError, match="absolute"):
            SqliteStorage(bad)
    SqliteStorage(":memory:").close()


def test_open_storage_errors_name_the_scheme_not_the_url():
    with pytest.raises(ValueError, match="unknown storage backend 'oracle'.*sqlite"):
        open_storage("oracle://host:1521/service")
    with pytest.raises(ValueError, match="carries a password") as caught:
        open_storage("sqlite://user:s3cret@host/x.db")
    assert "s3cret" not in str(caught.value)
    with pytest.raises(ValueError, match="scheme"):
        open_storage("rex.db")
    for bad in ("1sqlite://x", "s ql<script>://x", "sq_l://x", "://x"):
        with pytest.raises(ValueError, match="scheme is not valid") as caught:
            open_storage(bad)
        assert bad.partition("://")[0] not in str(caught.value) or not bad.partition("://")[0]
    with pytest.raises(ValueError, match="sqlite storage URL cannot be parsed") as caught:
        open_storage("sqlite://[secret-host/x.db")
    assert "secret" not in str(caught.value)


def test_custom_backend_table_without_global_state():
    seen = []

    def factory(url):
        seen.append(url)
        return SqliteStorage()
    store = open_storage("mem://x", backends={**BACKENDS, "mem": factory})
    assert isinstance(store, Storage) and seen == ["mem://x"]
    store.close()
    with pytest.raises(TypeError):
        BACKENDS["mem"] = factory  # type: ignore[index]
    with pytest.raises(ValueError, match="unknown"):
        open_storage("mem://x")


def test_costs_survive_a_restart_and_wal_is_on(tmp_path):
    path = tmp_path / "sub" / "rex.db"
    with open_storage(_url(path)) as store:
        store.record_cost({"scope": "large", "usd": 1.5, "ts": 10.0})
        store.append_audit({"kind": "gateway.call", "ts": 10.0})
        store.save_session("s", {"n": 1})
    with SqliteStorage(path) as store:
        assert store.spent("large", 0.0) == 1.5 and store.load_session("s") == {"n": 1}
        assert store.schema_version() == SCHEMA_VERSION
    with sqlite3.connect(path) as raw:
        assert raw.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert raw.execute("SELECT version FROM schema_version").fetchall() == [(SCHEMA_VERSION,)]


def test_existing_empty_database_is_migrated(tmp_path):
    path = tmp_path / "old.db"
    sqlite3.connect(path).close()
    with SqliteStorage(path) as store:
        assert store.schema_version() == SCHEMA_VERSION
        store.migrate()
        assert store.schema_version() == SCHEMA_VERSION


def test_newer_schema_is_refused_and_the_file_is_left_alone(tmp_path):
    path = tmp_path / "new.db"
    SqliteStorage(path).close()
    with sqlite3.connect(path) as raw:
        raw.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
    raw.close()
    with pytest.raises(StorageError, match="newer than this rexlib"):
        SqliteStorage(path)
    with sqlite3.connect(path) as raw:
        assert raw.execute("SELECT version FROM schema_version").fetchone()[0] == SCHEMA_VERSION + 1
    raw.close()


def test_foreign_database_is_refused_and_left_alone(tmp_path):
    path = tmp_path / "foreign.db"
    with sqlite3.connect(path) as raw:
        raw.execute("CREATE TABLE notes (x TEXT)")
    raw.close()
    with pytest.raises(StorageError, match="no schema_version table"):
        SqliteStorage(path)
    with sqlite3.connect(path) as raw:
        names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    raw.close()
    assert names == {"notes"}


def test_file_database_must_be_in_wal(tmp_path, monkeypatch):
    class NoWal(sqlite3.Connection):
        def execute(self, sql, *args):
            return super().execute("PRAGMA journal_mode" if sql == "PRAGMA journal_mode=WAL" else sql, *args)
    real = sqlite3.connect
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: real(*a, factory=NoWal, **k))
    with pytest.raises(StorageError, match="not in WAL mode"):
        SqliteStorage(tmp_path / "nowal.db")


def test_failed_rollback_keeps_the_original_error(tmp_path, monkeypatch):
    path = tmp_path / "new.db"
    SqliteStorage(path).close()
    with sqlite3.connect(path) as raw:
        raw.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
    raw.close()
    real_run = SqliteStorage._run

    def run(self, sql, params=()):
        if sql == "ROLLBACK":
            raise StorageError("rollback failed")
        return real_run(self, sql, params)
    monkeypatch.setattr(SqliteStorage, "_run", run)
    with pytest.raises(StorageError, match="newer than this rexlib"):
        SqliteStorage(path)


def test_audit_user_index_exists(tmp_path):
    path = tmp_path / "idx.db"
    SqliteStorage(path).close()
    with sqlite3.connect(path) as raw:
        cols = [r[2] for r in raw.execute("PRAGMA index_info(audit_user_ts)")]
    raw.close()
    assert cols == ["user_id", "ts"]


def test_unopenable_path_is_a_storage_error(tmp_path):
    folder = tmp_path / "is_a_folder.db"
    folder.mkdir()
    with pytest.raises(StorageError, match="cannot open"):
        SqliteStorage(folder)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_new_files_are_owner_only(tmp_path):
    path = tmp_path / "private" / "rex.db"
    with SqliteStorage(path) as store:
        store.append_audit({"kind": "a"})
        for file in (path, Path(f"{path}-wal")):
            assert stat.S_IMODE(file.stat().st_mode) == 0o600, file
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


def test_two_stores_share_one_file(tmp_path):
    path = tmp_path / "shared.db"
    stores = [SqliteStorage(path), SqliteStorage(path)]

    def work(store):
        for _ in range(50):
            store.record_cost({"scope": "x", "usd": 0.5})
    threads = [threading.Thread(target=work, args=(s,)) for s in stores]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert stores[0].spent("x", 0.0) == stores[1].spent("x", 0.0) == 50.0
    for store in stores:
        store.close()


def test_repr_has_no_surprises():
    with SqliteStorage() as store:
        assert repr(store) == "SqliteStorage(':memory:')"
