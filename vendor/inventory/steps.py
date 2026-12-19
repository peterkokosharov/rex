# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Peter Kokosharov
# Author: Peter Kokosharov <peter.kokosharov@gmail.com>
# AI models: claude-sonnet-5-5
"""Migration steps m4 (aifw baseline) and m5 (facts). Released steps are never edited."""

from __future__ import annotations

import sqlite3

from .db import columns, table_names

STATUS = "CHECK (status IN ('active', 'planned', 'broken', 'retired', 'unknown'))"

M4_TABLES = (
    "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    f"""CREATE TABLE IF NOT EXISTS machines (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, os TEXT, arch TEXT, python TEXT,
        user_name TEXT, role TEXT, status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT,
        ram_mb INTEGER, updated_at TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS services (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT, account TEXT,
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS providers (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, kind TEXT, base_url TEXT,
        free_tier INTEGER NOT NULL DEFAULT 0 CHECK (free_tier IN (0, 1)),
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS keys (
        id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE,
        service_id INTEGER REFERENCES services(id) ON DELETE SET NULL,
        provider_id INTEGER REFERENCES providers(id) ON DELETE SET NULL, kind TEXT,
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT,
        CHECK (service_id IS NULL OR provider_id IS NULL))""",
    f"""CREATE TABLE IF NOT EXISTS models (
        id INTEGER PRIMARY KEY, alias TEXT NOT NULL UNIQUE, model_id TEXT NOT NULL,
        provider_id INTEGER NOT NULL REFERENCES providers(id) ON DELETE RESTRICT,
        key_id INTEGER REFERENCES keys(id) ON DELETE SET NULL,
        tier TEXT NOT NULL DEFAULT 'unknown' CHECK (tier IN ('free', 'paid', 'unknown')),
        context_window INTEGER, cost_per_1k REAL,
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS tools (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL,
        machine_id INTEGER REFERENCES machines(id) ON DELETE SET NULL,
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT, UNIQUE (name, machine_id))""",
    f"""CREATE TABLE IF NOT EXISTS projects (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, title TEXT, kind TEXT,
        path TEXT NOT NULL UNIQUE, repo INTEGER NOT NULL DEFAULT 0 CHECK (repo IN (0, 1)),
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT)""",
    "CREATE INDEX IF NOT EXISTS idx_keys_service ON keys(service_id)",
    "CREATE INDEX IF NOT EXISTS idx_keys_provider ON keys(provider_id)",
    "CREATE INDEX IF NOT EXISTS idx_models_provider ON models(provider_id)",
    "CREATE INDEX IF NOT EXISTS idx_models_tier ON models(tier)",
    "CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status)",
)

#: Columns aifw added in v3 to machines; a v3 database may still lack them.
V3_COLUMNS = (("machines", "ram_mb", "INTEGER"), ("machines", "updated_at", "TEXT"))


def m4_baseline(conn: sqlite3.Connection) -> None:
    """All v4 tables (``IF NOT EXISTS``) plus the two v3 columns: a fresh db and an
    old v3 db both reach exactly v4."""
    for statement in M4_TABLES:
        conn.execute(statement)
    for table, column, declaration in V3_COLUMNS:
        if column not in columns(conn, table):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")


M5_TOOLS = f"""CREATE TABLE tools_v5 (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    machine_id INTEGER REFERENCES machines(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'active' {STATUS}, notes TEXT,
    path TEXT, home TEXT, version TEXT, version_raw TEXT, version_cmd TEXT, vendor TEXT,
    owner TEXT,     -- version/package manager or IDE that owns the install (guessed from the path)
    flags TEXT,     -- comma list: default, PATH, shim, has-javac ...
    cost TEXT,      -- most expensive step used for the version: c1 lookup .. c5 slow command
    tags TEXT,
    kind TEXT,      -- variant of the install: jdk, jre, sdk, distro name ...
    category TEXT,  -- language, build, vcs, container, db, ide, editor, shell, runtime, lsp, debugger, agent
    source TEXT CHECK (source IS NULL OR source IN ('path', 'registry', 'dir', 'env')),
    checked_at TEXT)"""

M5_NEW_TABLES = (
    f"""CREATE TABLE hosts (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL,
        machine_id INTEGER REFERENCES machines(id) ON DELETE CASCADE,
        tool_id INTEGER REFERENCES tools(id) ON DELETE SET NULL,
        api_styles TEXT, config_hint TEXT,
        status TEXT NOT NULL DEFAULT 'active' {STATUS}, checked_at TEXT, UNIQUE (name, machine_id))""",
    """CREATE TABLE gateways (
        id INTEGER PRIMARY KEY, name TEXT NOT NULL,
        machine_id INTEGER REFERENCES machines(id) ON DELETE CASCADE,
        port INTEGER NOT NULL CHECK (port BETWEEN 1 AND 65535),
        bind TEXT NOT NULL DEFAULT '127.0.0.1' CHECK (bind IN ('127.0.0.1', '::1')),
        api_style TEXT CHECK (api_style IS NULL OR api_style IN ('openai', 'anthropic', 'both')),
        health_path TEXT,
        last_ok_at TEXT, last_status TEXT CHECK (last_status IS NULL OR last_status IN ('up', 'up-auth', 'down')),
        checked_at TEXT, UNIQUE (machine_id, bind, port))""",
    """CREATE TABLE endpoints (
        id INTEGER PRIMARY KEY, gateway_id INTEGER NOT NULL REFERENCES gateways(id) ON DELETE CASCADE,
        model_id INTEGER REFERENCES models(id) ON DELETE SET NULL,
        served_name TEXT NOT NULL, checked_at TEXT, UNIQUE (gateway_id, served_name))""",
    "CREATE INDEX idx_tools_name ON tools(name)",
    "CREATE INDEX idx_hosts_tool ON hosts(tool_id)",
    "CREATE INDEX idx_endpoints_model ON endpoints(model_id)",
)

#: (table, column, declaration) added to existing tables by m5.
M5_COLUMNS = (
    ("machines", "os_version", "TEXT"), ("machines", "cores", "INTEGER"),
    ("machines", "disk_free_gb", "REAL"), ("machines", "checked_at", "TEXT"),
    ("services", "checked_at", "TEXT"), ("keys", "checked_at", "TEXT"),
    ("projects", "checked_at", "TEXT"),
    ("providers", "api_style", "TEXT"), ("providers", "checked_at", "TEXT"),
    ("models", "cost_in_mtok", "REAL"), ("models", "cost_out_mtok", "REAL"),
    ("models", "currency", "TEXT"), ("models", "checked_at", "TEXT"),
)


def m5_facts(conn: sqlite3.Connection) -> None:
    """machines/tools columns, tools keyed by (name, machine, path) (CR-1), hosts, gateways,
    endpoints, ``checked_at`` on every row table. Keeps every row."""
    for table, column, declaration in M5_COLUMNS:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {declaration}")
    conn.execute("UPDATE machines SET checked_at = updated_at")
    # SQLite cannot drop the old UNIQUE (name, machine_id): rebuild tools, keep the ids.
    conn.execute(M5_TOOLS)
    conn.execute("INSERT INTO tools_v5 (id, name, machine_id, status, notes) "
                 "SELECT id, name, machine_id, status, notes FROM tools")
    conn.execute("DROP TABLE tools")
    conn.execute("ALTER TABLE tools_v5 RENAME TO tools")
    conn.execute("CREATE UNIQUE INDEX ux_tools_install ON tools "
                 "(name, COALESCE(machine_id, -1), COALESCE(path, ''))")
    for statement in M5_NEW_TABLES:
        conn.execute(statement)
    assert "hosts" in table_names(conn)


def m6_tools_folder_source(conn: sqlite3.Connection) -> None:
    """``tools.source`` may now be ``tools-folder`` (the owner's portable ~/tools folder). SQLite cannot
    alter a CHECK: rebuild tools with the wider list, keep every row and id."""
    new = M5_TOOLS.replace("tools_v5", "tools_v6").replace(
        "'dir', 'env'", "'dir', 'env', 'tools-folder'")
    conn.execute(new)
    cols = ", ".join(columns(conn, "tools"))
    conn.execute(f"INSERT INTO tools_v6 ({cols}) SELECT {cols} FROM tools")
    conn.execute("DROP TABLE tools")
    conn.execute("ALTER TABLE tools_v6 RENAME TO tools")
    conn.execute("CREATE UNIQUE INDEX ux_tools_install ON tools "
                 "(name, COALESCE(machine_id, -1), COALESCE(path, ''))")
    conn.execute("CREATE INDEX idx_tools_name ON tools(name)")
    conn.execute("""CREATE TABLE facts (
        id INTEGER PRIMARY KEY, machine_id INTEGER NOT NULL REFERENCES machines(id) ON DELETE CASCADE,
        name TEXT NOT NULL,      -- section: containers, language, user_env, ports
        data TEXT NOT NULL,      -- the section as JSON (no host/user names, no env values but allow-listed)
        checked_at TEXT, UNIQUE (machine_id, name))""")
