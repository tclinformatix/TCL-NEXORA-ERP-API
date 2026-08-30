# Wave 2 — Project & Cost-Centre Spine

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22, amended 2026-08-26)

The organisational spine everything else hangs off: requisitions need a project
and a warehouse, BOQ needs project works, vouchers need cost centres.

---

## Source → target

| Old | Rows | New | Notes |
|---|---|---|---|
| `Accounting_CostCenterType` | 22 | `ProjectType` **and** `CostCenterType` | one old row seeds one of each |
| `Accounting_CostCenter` | 63 | `Project` **and** `CostCenter` | one old row becomes both, linked by `cost_center_project` |
| `Erp.OrderMaster` | 191 | `ProjectWorks` | the old "Project Division List" |
| `Erp.StockInfo` | 10 | `Warehouse` | the old "Project Location" |

The old system's "Project / Cost Center" screen is one table doing two jobs.
Nexora separates the concepts, so each old row fans out into two records.

Each target is a **separate upsert pass over the same source** rather than one
pass writing two models — that way both get real field-level diffing instead of
a companion write the upsert logic cannot see.

### Decisions applied

- **`project_code` = `{3 letters of name}{old id:04d}`** — `AJM0138`,
  `ARA0139`. Embedding the old id makes the code its own provenance marker,
  which is what lets a re-run re-attach after a lost mapping table, and keeps
  the two cost centres both named *Dummy Project* distinct.
- **`project_work_id` preserves `OrderNo`** (`JSR.R-202433-3`, max 22 chars in
  a 30-char field). These are document references the site teams recognise, not
  a numbering scheme — unlike account codes, which were regenerated.
- **Duplicate `OrderNo` suffixed.** `TST-260704-2` is used by OrderMasters 215
  (inactive) and 217 (active) under *different* cost centres, so both migrated
  as `TST-260704-2` and `TST-260704-2-2`.
- **Work status**: `IsActive = 0` → `cancelled`; otherwise `Status 1` →
  `in_progress`, `Status 0` → `pending`.
- **Warehouses linked by exact name match only**, unmatched left null and
  reported.

### `CustomerPONo` is the division name

Despite the column name, `Erp.OrderMaster.CustomerPONo` holds the work's actual
title — *"Division-2 Strengthening of Runway and Taxiway Including Shoulder"* —
and is populated on all 191 rows. The migrator this replaces fell back to
`f'Work {old_id}'` whenever it was blank, which would have been the visible name
for every project work had the column ever been empty.

---

## Results (2026-08-22)

| Entity | Created |
|---|---|
| ProjectType | 22 |
| CostCenterType | 22 |
| Project | 63 |
| CostCenter | 63 |
| ProjectWorks | 191 |
| Warehouse | 10 |
| **Total** | **371** — 0 skipped, 0 failed |

Verified: all 63 cost centres linked to their project, all 63 projects typed,
191 works across 47 projects, work status `pending 88 / in_progress 88 /
cancelled 15`, and both `TST-260704-2` and `TST-260704-2-2` present.

Duration 19.5s first run, **1.3s** on re-run.

### Warnings (not failures)

- **9 of 10 warehouses have no exact cost-centre name match** and are unlinked.
  Only *Project MMC* matched. Worth linking by hand in the UI:

  | Warehouse | Closest cost centre | Why no match |
  |---|---|---|
  | Kendua Netrokona | `Kendua Netrokona (WP-1) - RHD` | name has a suffix |
  | Dummy Project | `Dummy Project` ×2 | ambiguous — two cost centres share the name |
  | TCL Central Store, Jashore Airport, KGECOM_Beta, Test CA Location, Dhaka 01, Warehouse CA, Test Tcl Info | — | no corresponding cost centre |

- **5 warehouses have a NULL `StockType`** and were defaulted to `CENTRAL`. The
  existing `STOCK_TYPE_MAPPING` covers `'D'` and `''` but not NULL.
- **3 cost centres have no manager** (`ManagerId = 0` — none recorded in the old
  system).

---

## The bug that made the whole migration invisible (2026-08-26)

Reported as *"the requisition list returns 0"*. It was not a requisition bug and
not a data bug. **All 63 migrated projects had `project_location = NULL`**, and
Nexora scopes every list by

```python
.filter(project__project_type__company=company,
        project__project_location__in=locations)
```

SQL `IN` never matches NULL, so all 15,293 requisitions were dropped — and this
lookup appears **107 times across 46 files**, so the same was true of warehouses,
project works, BOQ, purchase orders, GRNs, issues and stock. Even a superuser
holding every location saw nothing.

**Why the migrator left it null:** KGeCom has no location concept to map from.
`Accounting_CostCenter` is `(CostCenterId, CostCenterTypeId, Name, ShortName,
CompanyId, CreatedBy, CreatedDate, ModifiedBy, ModifiedDate, IsActive, Status,
ManagerId)`, `dbo.Employee` has no location column, and no table among the 357
carries a site. There was nothing to migrate, so the field was silently skipped —
and being *optional on the model* (`null=True, blank=True`) meant nothing
complained, even though the UI always supplies one.

**The countermeasure** (instruction 5), per the client's decision on 2026-08-26:

* `DataMigratorConfiguration.DEFAULT_LOCATION` resolves the company's active
  head-office location — `MIGRATION_DEFAULT_LOCATION_REF` overrides it — scoped
  by `company_reference_id`, because this database also holds 13 location
  snapshots belonging to a company that no longer exists in it.
* `ProjectUpsertMigrator` sets it on create, and lists `project_location` in
  `update_exclude` so a location a human later chooses in the UI is **never**
  overwritten by a re-run.
* `backfill_project_locations()` fills only nulls, for projects the migration
  owns. It is a separate pass because the upsert fast path skips rows whose
  *source* hash is unchanged, and `project_location` is not source-derived — so
  rows created before the fix would otherwise have stayed null forever. This is
  the same shape as the manager bug below: an improvement on the **target** side,
  which the hash cannot see.

**The same defect one join out:** 9 of 10 warehouses had `project = NULL`,
because the warehouse is linked by exact name match and only *Project MMC*
matched. `WarehouseCreateSerializer.validate_project` raises *"Project is
required"*, so the application itself never creates one without — a null project
is purely a migration artefact, and it hid the warehouse from every stock, GRN,
issue and transfer list. Unmatched warehouses now fall back to
`DataMigratorConfiguration.DEFAULT_PROJECT` (the *Head Office* project, from old
cost centre 142).

`cost_center` deliberately does **not** fall back. It decides where a count
variance posts, which is finance's call rather than a default's — the
stock-count file carries an optional `cost_center` column for exactly that.
So "3 warehouses holding stock have no cost centre" remains an open cutover item.

**Prerequisite discovered while fixing it:** the ERP's `LocationModelSnapshot`
was stale — HRM location 4 is *Head Office*, but the snapshot called it *Dhaka
North City Corporation (DNCC) Project*. `SyncService().sync_locations(full=True)`
corrected all 6 of the company's locations and must run **before** wave 2.

**Wave 15 gained two invariants** so this cannot silently recur: *migrated
projects with no location* and *migrated warehouses with no project*, both
expected 0. Every count and every total reconciled perfectly while the entire
migration was unreachable from the UI — existing is not the same as visible.

---

## Two bugs found and fixed during this wave

**1. Every cost-centre manager was being lost.** The migrator this replaces
resolved managers as `f"TCL{ManagerId}"`. `ManagerId` is `dbo.Employee.Id`
(842, 863, 871 …), never a code suffix, so `TCL842` matched nothing and *all 63*
cost centres would have migrated with a null manager. Resolution now goes
through `EmployeeResolver`, and 60 of 63 have a manager.

**2. The actor scanner missed `Accounting_CostCenter.ManagerId`.** Wave 2
surfaced one manager (`Employee.Id 889` = TCL10070, Bablu) that the employee
back-fill had never seen, because that column was not in `ACTOR_COLUMNS`. Added,
along with `Accounting_CostCenter`/`CostCenterType` `CreatedBy`/`ModifiedBy`.
The re-scan found 129 code values and 125 row ids (up from 127/124).

That fix exposed a **third, structural problem**: the upsert fast path skips any
row whose *source* hash is unchanged, so the cost centre would have kept its null
manager forever even after the employee was back-filled — the improvement was on
the *target* side, which the hash cannot see. Added
`migrate_kgecom --refresh`, which bypasses the fast path. Re-running wave 2 with
it updated exactly 2 records (the Project and CostCenter for Bablu) and left the
other 369 untouched.

`--refresh` is the right tool whenever a dependency improves rather than the
source changing.

---

## Files

| File | Role |
|---|---|
| `project_migrator/project_migrator/type_upsert_migrators.py` | ProjectType + CostCenterType |
| `project_migrator/project_migrator/center_upsert_migrators.py` | Project + CostCenter |
| `project_migrator/project_migrator/project_works_upsert_migrator.py` | ProjectWorks |
| `inventory_migrator/warehouse_upsert_migrator.py` | Warehouse |
| `project_migrator/project_migrator/wave_orchestrator.py` | wave entry point |
| `config.py` | `DEFAULT_LOCATION` / `DEFAULT_PROJECT` resolution |

Artifact: `project_migrator/project_mappings.json`.

The superseded `cost_center_migrator.py`, `cost_center_type_migrator.py`,
`project_works_migrator.py` and `inventory_migrator/warehouse_migrator.py`
remain on disk for reference and are no longer wired into the runner.

---

## Verification

- Idempotent: re-run gave `created 0, updated 0, unchanged 371` in 1.3s.
- Reconciles exactly: 371 migrated + 0 skipped = 371 source rows.
- `TCL10070` (Bablu, Inactive) now manages *Brahmaputra Bridge*.
- No unresolved managers remain.

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Dry run | 371 rows, 0 skipped, 0 failed |
| 2026-08-22 | Live run | 371 created; 1 manager unresolved, 9 warehouses unlinked |
| 2026-08-22 | Fixed actor scanner, back-filled TCL10070, synced | snapshot 457 → 458 |
| 2026-08-22 | Re-ran with `--refresh` | 2 updated, 369 unchanged — manager linked |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated — PASS |
| 2026-08-26 | Traced "requisition list returns 0" to `project_location = NULL` on all 63 projects | not a data bug; 107 call sites in 46 files affected |
| 2026-08-26 | `sync_locations(full=True)` | 6 locations corrected; HRM ref 4 restored to *Head Office* |
| 2026-08-26 | Added default-location resolution + backfill, ran live | 63 projects tagged; requisitions visible 0 → **15,293** |
| 2026-08-26 | Warehouse default project, re-ran with `--refresh` | 9 updated, 362 unchanged; warehouses visible 1 → **10** |
| 2026-08-26 | Full reconciliation with 2 new invariants | **52 of 52 pass** |
