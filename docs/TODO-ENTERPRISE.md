# TODO: enterprise edition

Status: open task, not started. Owner decision 2026-11-29: the home edition is built now; the enterprise edition is
documented here so it can be added later **without touching the core**. What exists now are **enterprise
extension points, estimate on request**; no effort is promised in hours.

The storage interface of section 2 is built now on SQLite for the home edition (rexlib design
[2026-11-29-rexlib-1.0.md](design/2026-11-29-rexlib-1.0.md), R11, step DB1); the other backends and the oversight
layer stay open.

## 1. Principle

- One engine for home and enterprise: `rexlib` + `kikolib`. There is no second engine and no fork.
- The system runs on its own. The enterprise layer adds **oversight and accountability** (who may do what, who
  approved what, what it cost), never the motor.
- The enterprise layer is an app-level package that plugs into extension points the core already has. With it
  switched off (the default) the home edition behaves exactly as today.

## 2. Storage

Accounting, audit and session data go through one small storage interface. Nothing else in the code base talks to a
database.

- Home: SQLite via stdlib `sqlite3` (the production code stays stdlib only).
- Enterprise: Oracle or MS SQL Server, through a driver plugged in at the enterprise **app** level (pip is allowed
  there, e.g. `oracledb`, `pyodbc` or another SQL Server driver). The core never imports a driver.
- Selected by one config line, resolved by `rexlib.settings`:

```
storage.backend = sqlite:///~/.rex/rex.db          # home default
storage.backend = oracle://host:1521/service       # enterprise; plugin name = URL scheme
storage.backend = mssql://host/database
```

The scheme names a registered backend (a plain `name -> factory` table); the enterprise package registers
`oracle` and `mssql` at start-up. Credentials never sit in the URL; they come from the key store (section 3).

Sketch of the interface (a handful of methods, all plain data in and out):

```python
class Storage(Protocol):
    def append_audit(self, event: dict) -> None: ...                 # append-only
    def query_audit(self, **filters) -> Iterable[dict]: ...          # who / what / when / session
    def record_cost(self, entry: dict) -> None: ...                  # model, tokens, price, session, user
    def spent(self, scope: str, since: float) -> float: ...          # budget checks
    def save_session(self, session_id: str, data: dict) -> None: ...
    def load_session(self, session_id: str) -> dict | None: ...
    def migrate(self) -> None: ...                                   # schema version, idempotent
    def close(self) -> None: ...
```

SQL dialect differences stay inside each backend; the interface speaks dicts, timestamps and strings only.

## 3. Oversight layer (switched on by config)

One config switch (for example `enterprise.enabled = true`) loads the enterprise package. It provides:

- **Roles**: who may run which tools, models, folders and budgets (user, approver, admin). Roles map to permission
  rules the core already understands; identity comes from the OS user or a plugged-in identity source.
- **Approvals ("green button")**: before a risky action the permission request is routed to an approver, who answers
  allow or deny. The requester waits, with a timeout that means deny.
- **Audit trail**: every approval and decision is stored with who, what, when, why and the request id. Append-only;
  the enterprise store may add tamper evidence (hash chain).
- **Security protocols**: keys come from the OS or enterprise vaults through the `kikolib` key store (never from
  files in the project); network allow-lists for model endpoints and tools; no secrets in prompts, logs or audit
  data.
- **Ticketing integration**: a generic outbound webhook and a small REST endpoint (create / update / comment,
  approval callback). No vendor lock-in: any ticketing system is a thin adapter over those two.

## 4. How it hooks into today's code

| Enterprise need | Existing hook |
|-----------------|--------------|
| Approvals | The permission gate asks an `asker` (`docs/AI-REX-AGENT-API.md`, "Events": `permission`, `permission_done`). The enterprise approver is **an asker implementation** that forwards the `PermissionRequest` (id, tool, kind, summary, detail, args, rule) to the approver and returns the decision; it must answer `deny` on stop, close or timeout, as the API doc requires. |
| Audit | The same events (`permission`, `permission_done`, tool and turn events) are consumed as data and written with `append_audit`. The gateway audit events (`docs/design/2026-11-29-rexlib-1.0.md`, R4a, G3) go to the same sink. |
| Cost and budgets | `rexlib.gateway` `CostMeter`, price table and the soft daily cap. The enterprise package adds per-user and per-project scopes by supplying a storage-backed meter and `CostCapExceeded` policy. |
| Configuration | `rexlib.settings` resolver (schema table, env > file > default): the enterprise package contributes its own schema table (`storage.*`, `enterprise.*`); the core reads nothing at import time. |

## 5. What must stay true now (so this stays cheap later)

1. No direct `sqlite3` calls outside the storage module. Any new persistence goes through the `Storage` interface.
2. Audit events are **data** (plain dicts with stable field names, timestamps, request ids), not log lines.
3. Approvals are an asker implementation. The gate has no second approval path and no UI assumption.
4. Cost accounting writes through one meter; budgets are read through one call (`spent`).
5. Settings go through `rexlib.settings`; no `os.environ` reads scattered in the engine.
6. The core never imports an enterprise or database driver; plugins register by name in a table.
7. Keys only through the `kikolib` key store.
8. Home defaults stay stdlib only and need no enterprise code to run.

## 6. Open points

- Identity source: OS user only, or a pluggable identity provider; how an approver is authenticated.
- Approver channel: web page, messenger, ticket comment, or several; timeout length and escalation.
- Audit retention, tamper evidence and export format.
- Multi-user deployment: one shared server process or one process per user; where the shared storage lives.
- Whether per-user budgets belong in `rexlib.gateway` itself or only in the enterprise package.
- Schema migration policy across storage backends.
- Test strategy: a contract test suite every `Storage` backend must pass (home SQLite runs it in CI; enterprise
  backends run it against their own databases).
