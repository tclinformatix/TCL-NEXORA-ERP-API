# Phase 1 — Foundation

Read `00_INSTRUCTIONS.md` first. Status: **DONE** — gaps 1-11 were closed in phase 1 and have been exercised by all fifteen waves since. Gaps 12-14 were found later, on 2026-08-26. 12 is configuration the finance team owns, 13 was fixed in wave 2, and 14 is the pre-flight that makes both of them impossible to miss again.

Everything here exists to make the per-module migrators short, safe and
re-runnable. No business data moves in this phase.

---

## Gaps this phase closes

| # | Gap | Fix |
|---|---|---|
| 1 | `config.py` calls `CompanyModelSnapShot.objects.get()` **in the class body**, so a wrong `COMPANY_ID_NEW` raises during `admin.autodiscover()` and breaks every `manage.py` command | Lazy resolution via `classmethod` + cache |
| 2 | Split-brain targeting: raw `psycopg2` points at `NEXORA_ERP_TEST` while the ORM writes to `NEXORA_ERP_TRUE_TEST` | Delete `PostGresSQl`. ORM is the only write path. Fix `old_database_server` → `localhost\SQLEXPRESS` |
| 3 | `MAPPING_FOLDER_PATH` is CWD-relative and the folder does not exist — mappers silently load nothing, so re-runs duplicate | DB-backed `MigrationMap`; JSON becomes an export artifact per module folder |
| 4 | Migrators are create-only (`if has_x(): skip`) | `UpsertMigrator` base with source-row hashing and field-level diff |
| 5 | Service layers are request-coupled (`VendorUtils(request)`) | `context.py` — synthetic migration actor + request stub |
| 6 | Historical documents must land in final state without spawning live approval tasks or notifications | `migration_mode()` suppression context manager |
| 9 | Migrators silently drop rows with only a `print()` | `MigrationRun` + `MigrationIssue`, surfaced as a reconciliation report |
| 10 | No dry-run, no ordered "run everything" entry point | `manage.py migrate_kgecom` |
| 11 | `requisition_migrator._resolve_employee` dead `TCL` prefix fallback; `unregistered_employee_ids` rebuilt list→set per miss (O(n²)) | Fixed in the bug-fix pass |
| 12 | **`ProcurementAccountingConfig` has no row.** Every inventory and procurement journal service requires one — GRN, material issue, stock transfer, opening stock, debit note, vendor bill all refuse to post without it. No wave hit it because wave 6 owns the general ledger and wave 11 posts no journals, so nothing in the migration ever asked for it. Found by wave 14's live posting test. | **Open — finance's call**, not a migrator's: it names the GL accounts inventory, GRN-clearing and variance post to. Surfaced by `reconcile_migration` as an open cutover item |
| 13 | **A record Nexora cannot see is as good as unmigrated.** Every list scopes by `project__project_location__in=<the user's locations>` — 107 call sites in 46 files — and SQL `IN` never matches NULL. `Project.project_location` is `null=True` on the model but always supplied by the UI, and KGeCom has no location to migrate, so all 63 projects landed null and **every** migrated record was invisible, superusers included. The same shape hid 9 of 10 warehouses via a null `project`. | `DEFAULT_LOCATION` / `DEFAULT_PROJECT` in `config.py`, set on create and back-filled for nulls only, never overwriting a human's later choice. Two wave-15 invariants now fail loudly if either returns. See `05_WAVE2_PROJECT_COST_CENTER.md` |
| 14 | **Both of the above were found only *after* a run reported success.** Nothing checked, before writing, whether the things a human must seed were actually seeded — and neither KGeCom nor any migrator can supply them. | `base/preflight.py`: a register of prerequisites, each naming what breaks without it and how to satisfy it. `migrate_kgecom` checks the ones that apply to the modules it is about to run and **holds those modules back**; `manage.py migration_preflight` runs the same checks on their own |

---

## Deliverables

### `config.py` (modify)
- `company()` classmethod, cached, resolving from `COMPANY_ID_NEW` if set and
  present, else the sole `CompanyModelSnapShot` when unambiguous. Never raises
  at import.
- Keep the existing `OLD_DB_TABLES` / value maps; add the tables the new
  modules need.
- `MAPPING_FOLDER_PATH` becomes a helper that resolves **relative to each
  module's own package directory** (instruction 7), not a single global folder.

### `connection.py` (modify)
- Drop `PostGresSQl` entirely.
- `MSSM.get_old_db_connection()` reads the server from env with a working
  default (`localhost\SQLEXPRESS`), tries ODBC Driver 18 then 17.

### `models.py` (extend)
Three real tables alongside the existing admin proxies:

- **`MigrationRun`** — `module`, `started_at`, `finished_at`, `mode`
  (`dry_run` / `live`), `status`, `stats` (JSON), `triggered_by`
- **`MigrationIssue`** — `run` FK, `module`, `entity`, `old_pk`, `severity`
  (`skip` / `warn` / `error`), `reason`, `detail` (JSON)
- **`MigrationMap`** — `module`, `entity`, `old_pk`, `new_pk`, `source_hash`,
  `first_migrated_at`, `last_updated_at`, `status`.
  Unique on `(module, entity, old_pk)`; indexed on `(module, entity)`.

### `base/` (new package)
- `upsert_migrator.py` — `UpsertMigrator` ABC. Subclass implements
  `fetch_source()`, `source_pk(row)`, `build_payload(row)`,
  `create(payload)`, `update(obj, payload, changed_fields)`. Base handles
  hashing, diffing, batching, dry-run, stats, issue recording.
- `mapping_store.py` — `MappingStore`, DB-backed, with
  `export_json(path)` writing the module's own JSON artifact.
- `hashing.py` — stable hash of a source row (sorted keys, normalised
  `Decimal` / `datetime` / `None`).
- `reporting.py` — reconciliation report: source count vs created vs updated
  vs unchanged vs skipped-with-reason.

### `context.py` (new)
- `migration_actor()` → company, system employee, audit request stub for
  request-coupled services.
- `migration_mode()` context manager suppressing notification dispatch and
  signatory task auto-generation.

### `management/commands/migrate_kgecom.py` (new)
`--module <name>|all`, `--dry-run`, `--limit N`, `--since <date>`,
`--batch-size`, `--report`. Honours the wave order from `01_MASTER_PLAN.md`
and refuses to run a wave whose dependencies have not completed.

### Bug-fix pass over existing migrators
COA, journal, bank, project/cost-centre, BOQ, inventory, requisition — port to
the new base, remove dead code, replace `print()` with issue records.

---

## Verification for this phase

1. `python manage.py check` passes with a deliberately wrong `COMPANY_ID_NEW`
   (proves gap 1 is closed).
2. `python manage.py migrate_kgecom --module all --dry-run` runs end to end and
   writes nothing.
3. `MigrationMap` round-trips: write, export JSON to the module folder, reload.

---

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Plan written | DONE |
