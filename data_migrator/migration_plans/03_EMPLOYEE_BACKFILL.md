# Phase 2 — Employee Back-fill

Read `00_INSTRUCTIONS.md` first. Status: **DONE** (2026-08-22)

Runs before every other module: each old document carries a `created_by`, and
usually a requester, an approver and a modifier. Nexora will not accept a
document whose author it cannot name, so the old migrators simply dropped those
rows.

---

## The problem

Old documents reference people in three incompatible ways, sometimes in
neighbouring columns of the same table:

| Form | Example | Where |
|---|---|---|
| `varchar` employee code | `'TCL16019'` | `Erp.Requisition.RequisitionBy`, most `CreatedBy` |
| `bigint` internal row id | `842` | `Erp.MaterialReceive.ReceivedBy`, `SignatoryApprovalMap.EmployeeId` |
| `varchar` free text | `'Md Masum'` | `Erp.PurchaseOrder.CreatedBy`, `Erp.OrderDetail.CreatedBy` |

The bigint form is `dbo.Employee.Id`, **not** the `TCL…` code — a distinction
the old requisition migrator missed. It tried the code, then retried with an
`f"TCL{id}"` prefix, which never matches anything because those columns already
hold the full code.

## Resolution strategy

1. Exact employee code in `EmployeeModelSnapshot`
2. Numeric → `dbo.Employee.Id` → its code → snapshot
3. Exact code in `dbo.Employee` → snapshot
4. **Unique** name match in `dbo.Employee` → its code (ambiguous names are not a resolution)
5. Unresolved → recorded, and optionally replaced by `TCLMIGRATION`

## Back-fill flow

HRM owns employee records; ERP only holds a synced snapshot. Writing employees
directly into the ERP snapshot would be overwritten by the next sync, so the
flow crosses projects:

1. **ERP** scans and writes `employee_backfill_payload.json`
2. **HRM** `backfill_employees_from_erp --payload <file> --apply` creates them
   as `Inactive` (all fields but `employee_id` and `employee_status` are nullable)
3. **ERP** `SyncService.sync_employees(full=True)` pulls them into the snapshot

`Inactive` is deliberate — these are historical actors recovered from an old
system, not current staff.

---

## Files

| File | Role |
|---|---|
| `employee_migrator/actor_scanner.py` | `ACTOR_COLUMNS` map; `OldEmployeeDirectory`; `ActorScanner` |
| `employee_migrator/employee_resolver.py` | `EmployeeResolver` — **the lookup every downstream migrator must use** |
| `employee_migrator/hrm_backfill.py` | scan → payload → sync → verify |
| `employee_migrator/orchestrator.py` | `run()` entry point for the registry |
| `HRM Backend/employee/management/commands/backfill_employees_from_erp.py` | HRM-side creation |

Artifacts written into this module's own folder (instruction 7):
`employee_backfill_payload.json`, `employee_backfill_report.json`.

---

## Results (2026-08-22)

Scanned 23 tables for `CompanyId = 2`: **127 distinct code values**, **124
distinct row ids** → 251 references.

| Outcome | Count |
|---|---|
| Resolved | 245 |
| — matched by name (free text in `CreatedBy`) | 11 |
| Back-filled into HRM as `Inactive` | 39 |
| Already in the snapshot | 206 |
| Unresolvable | 6 |

HRM sync: `processed 457, created 39, updated 418, failed 0`. ERP snapshot went
418 → 457. **All referenced employees are now resolvable.**

### The 6 unresolvable references

None belong to Tanvir Constructions and none blocks a document — all sit in
`CreatedBy`/`ModifiedBy`, which fall back to `TCLMIGRATION`.

| Value | Kind | Seen in |
|---|---|---|
| `BS0001` | code | `ComparativeStatement.CreatedBy`, `ComparativeStatementDetail.CreatedBy` |
| `BS0003` | code | `Erp.StockAdjustDetail.CreatedBy`, `POTremsAndCondition.CreatedBy` |
| `KG4291` | code | `Erp.StockAdjustDetail.CreatedBy` |
| `TCL0001` | code | `Erp.ChequeRegister.ModifiedBy`, `Erp.OrderMaster.CreatedBy` |
| `TCL15001` | code | `Erp.OrderDetail.CreatedBy` / `.ModifiedBy` |
| `KG ISS Test` | free text | `Erp.StockAdjust.CreatedBy` |

`BS…` and `KG…` are other companies' prefixes; `KG ISS Test` is test data.
`TCL0001` / `TCL15001` exist in no `dbo.Employee` row at all.

### The 11 name-matched references

`Anisul Haque`→TCL11001, `Engr. Imran Islam`→TCL10009, `Mahit Laskar`→TCL10033,
`Md Masum`→TCL10032, `Md. Mahadee Hasan Shourav`→TCL10113,
`Md. Noornobe Akondo`→TCL10073, `Md.Rayhan Kabir`→TCL80001,
`Mohammad Mahbub Alam`→TCL10127, `Mohammad Unus Ali`→TCL10123,
`Tanvir Ahmed`→TCL10001, `Test Informatix`→TCL91919.

---

## Verification

- Idempotent: second live run reported `created 0, updated 0, unchanged 245`
  and short-circuited before the HRM sync (0.5s vs 18.6s).
- HRM: `Active 418, Inactive 39`, all on company 2.
- Counts reconcile: 39 + 206 + 6 = 251 source references.

## Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Dry run | 245 resolved, 39 missing, 6 unresolvable |
| 2026-08-22 | HRM `--apply` | 39 employees created as Inactive on company 2 |
| 2026-08-22 | Live run + sync | snapshot 418 → 457; all references resolvable |
| 2026-08-22 | Idempotency re-run | 0 created, 0 updated — PASS |

---

## Amendment (2026-08-22, during wave 4) — directory-less actor codes

Wave 4 hit an author, `BS0003`, that this module had filed as "unresolvable"
rather than back-filled. It exists in **no employee table at all**: not
`dbo.Employee` (164 rows), not `dbo.[User]` (173 rows), not `AspNetUsers`
(empty). The account was deleted from the old system; only the code survives,
stamped on records that outlived it.

The gap: `ActorScanner.resolve()` puts a code-shaped value with no
`dbo.Employee` row into `unresolved`, and `missing_employees()` only walked
`resolutions`. So a code existing nowhere could never become a back-fill
candidate — the opposite of the standing instruction, which says to load any
un-findable id into HRM as Inactive.

Seven such codes exist, and they are not marginal:

| Code | Referenced by |
|---|---|
| `TCL0001` | Accounting_CostCenter, Accounting_CostCenterType, Erp.ChequeRegister, Erp.OrderDetail, Erp.OrderMaster, Erp.StockAdjust, Erp.Vendor, **SignatoryApprovalMap** |
| `BS0001` | ComparativeStatement, ComparativeStatementDetail |
| `BS0003` | Erp.StockAdjustDetail, POTremsAndCondition |
| `KG4291` | Erp.StockAdjustDetail |
| `TCL0026`, `TCL0041` | Accounting_CostCenter |
| `TCL15001` | Erp.OrderDetail |

**Fix:** `HRMBackfill._orphan_codes()` adds them to the worklist flagged
`directory_record: False`, so nobody later mistakes a code-only record for HR
data. HRM's creator already falls back to the code when no name is supplied,
which is correct here — no name survives to extract.

A counting bug surfaced alongside it: `unchanged` was
`len(resolutions) - len(missing)`, but the orphans live in `unresolved`, so they
were subtracted twice and the run reported `!! UNACCOUNTED: 7`. Now only
directory-sourced misses are discounted.

**Result:** 7 created in HRM as Inactive, snapshot **457 → 465**, and the module
reports *"all referenced employees are now resolvable"*. The single remaining
unresolvable reference is `'KG ISS Test'`, free text in
`Erp.StockAdjust.CreatedBy` that names no one.

Waves 1-3 needed no repair — they read `CreatedBy`/`ModifiedBy` only into the
row hash and map neither to a Nexora field. Confirmed by re-running wave 2 with
`--refresh`: 371 rows, 0 updated.

| Date | Action | Result |
|---|---|---|
| 2026-08-22 | Orphan-code fix + HRM `--apply` | 7 directory-less codes created as Inactive |
| 2026-08-22 | Live run + sync | snapshot 457 → 465; 254 = 7 created + 246 unchanged + 1 skipped |
