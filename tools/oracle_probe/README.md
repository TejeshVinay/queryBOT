# Oracle feasibility probe (Phase 00)

Standalone, read-only probe used to answer the external readiness questions in the master plan
before any connector code depends on them:

- Is the configured Oracle service reachable from this host?
- Which server version is it (19c / 21c / 23ai+)?
- Which schemas and object types are visible to the **restricted reporting identity**?

It is deliberately separate from `backend/`: it has its own locked environment and can be handed
to a DBA without exposing the application.

## Rules

- **No write tests against production.** Every statement is a `SELECT`; the session switches to
  `SET TRANSACTION READ ONLY` before any catalog query; the probe refuses non-SELECT statements.
- **No secrets in output.** Errors are reduced to an `ORA-xxxxx` code or the exception class name.
- **Missing configuration is `BLOCKED`, not a crash.** That is how the pilot records an external
  prerequisite that is not yet available.

## Usage

```powershell
$env:ORACLE_PROBE_DSN      = "alias_from_tnsnames_or_easy_connect"
$env:ORACLE_PROBE_USER     = "QB_REPORT"
$env:ORACLE_PROBE_PASSWORD = "***"
$env:ORACLE_PROBE_SCHEMAS  = "ALERT_APP,OTHER_REPORTING"
# optional, for wallets:
$env:ORACLE_PROBE_WALLET_DIR = "C:\oracle\wallet"

uv run python probe.py
```

Output (single JSON line):

```json
{"session_user":"QB_REPORT","status":"PASS","version":"Oracle Database 19c ...","visible":[{"object_count":2,"object_type":"TABLE","owner":"ALERT_APP"}]}
```

Without the environment variables it exits `2` with:

```json
{"notes":["missing:ORACLE_PROBE_DSN","missing:ORACLE_PROBE_USER","missing:ORACLE_PROBE_PASSWORD"],"reason":"missing_credentials","status":"BLOCKED"}
```

## Exit codes

| Code | Meaning |
|---|---|
| 0 | PASS — connected and read metadata |
| 1 | FAIL — configured, but connect/query failed |
| 2 | BLOCKED — missing credentials or schema list |

## Tests

```powershell
cd tools/oracle_probe
uv run pytest -q
```

The suite uses a fake driver, so it never contacts a database.

## What to record in the Phase 00 report

Copy the JSON output plus: Oracle version, Thin/Thick mode, wallet/network prerequisites, the
visible schema list, whether any ungranted object was visible (it must not be), and the date.
Do not paste credentials, connection strings containing credentials, or row data.
