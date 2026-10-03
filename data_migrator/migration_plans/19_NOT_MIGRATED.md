# What Was Not Migrated, and Why

Status: **COMPLETE** (2026-08-26)

Every wave records its own skips. This is the register of what was left out
*entirely* — whole tables, whole modules, and one body of real data that Nexora
has nowhere to put. It exists so that "we migrated everything" is a claim
somebody can audit rather than take on trust.

Three categories: **abandoned test data**, **another company's data**, and
**real data with no target**. The one open decision in the third — whether to
build a home for `Erp.OrderDetailProgress` — was **closed by the client on
2026-08-26: not to be migrated.** Nothing here is now outstanding.

---

## 1. Real data with no target in Nexora — decided, not migrating

### `Erp.OrderDetailProgress` — 20 rows, physical work progress on BOQ lines

This is **genuine operational data**. Twenty progress updates across 18 BOQ
lines, all 18 of which migrated, recorded between 2024-07-01 and 2026-02-08 by
real staff including `TCL10001` (the Managing Director), `TCL10006` and
`TCL10123`. The notes are real scope descriptions — *"Construction of
Contractors site office (300 Sq.-m), Consultant site office (200 Sq.-m) and
Field Laboratory building"*.

**Nexora has no model for it.** There is no BOQ-line progress table, no executed
quantity, no physical-progress field: `project_management` has only an
`in_progress` status choice, and `bulk_operations.progress_percent` tracks
upload jobs, not construction. Searching the codebase for a progress model
returns nothing.

So this cannot be migrated today, and it is the one place where the answer is
*build something*, not *decide something*. Instruction 5 asks for a
countermeasure where Nexora lacks the ability; the proportionate one for twenty
rows is **to preserve them here in full**, so nothing is lost and they can be
loaded in an afternoon once a target exists.

| id | BOQ line (old) | note | date | qty | by | active |
|---|---|---|---|---|---|---|
| 8 | 163 | For Yard development | 2025-03-25 | 1.0 | TCL10006 | True |
| 9 | 163 | For Yard development | 2025-03-25 | 100.0 | TCL10001 | True |
| 10 | 20726 | – | 2025-08-04 | 1.0 | TCL91919 | True |
| 11 | 20725 | – | 2025-08-04 | 5.0 | TCL91919 | True |
| 12 | 20721 | – | 2025-08-04 | 10.0 | TCL91919 | True |
| 13 | 20720 | – | 2025-08-04 | 4.0 | TCL91919 | True |
| 14 | 20719 | – | 2025-08-04 | 4.0 | TCL91919 | True |
| 15 | 20718 | grg | 2025-08-04 | 1.0 | TCL91919 | True |
| 16 | 20717 | rfgb | 2025-08-04 | 2.0 | TCL91919 | True |
| 17 | 20715 | – | 2025-08-04 | 30.0 | TCL91919 | True |
| 18 | 309 | na | 2025-08-04 | 110.0 | TCL91919 | True |
| 19 | 260 | Utility Repair at construction area | 2025-09-03 | 0.5 | TCL91919 | **False** |
| 20 | 5 | Provide vehicles … on rental basis … Jeep 1 No @ 24 months, Microbus 4 Nos @ 24 months | 2025-09-23 | 0.4496 | – | True |
| 21 | 4 | Construction of Contractors site office (300 Sq.-m), Consultant site office (200 Sq.-m) and Field Laboratory building (200 Sq.-m) | 2025-09-23 | 0.96 | – | True |
| 22 | 3 | Providing of furniture and field office equipment and maintenance of field Office | 2025-09-23 | 0.954 | – | True |
| 23 | 2 | Provision for living accommodation (480 sq.m) for the Employer | 2025-09-23 | 0.5657 | – | True |
| 24 | 22634 | – | 2024-07-01 | 1.0 | TCL10123 | True |
| 25 | 22632 | – | 2024-07-01 | 7000.0 | TCL10123 | True |
| 26 | 22631 | 1 Set Floor Beam Shutter | 2024-07-01 | 3000.0 | TCL10123 | True |
| 27 | 22634 | test | 2026-02-08 | 1.0 | TCL10123 | True |

Six of the twenty (`TCL91919`, and the two marked `grg` / `rfgb`) look like
trial entries; the rest do not. The old BOQ line ids map through
`MigrationMap(module='boq', entity='boq_line_items')`.

**Decision (client, 2026-08-26): do not migrate.** Nexora will not gain a BOQ
progress model for this, and these twenty rows are accepted as a deliberate
loss. The table above is kept anyway — it costs nothing, and it is the whole of
the data, so if the decision is ever revisited nobody has to go back to a
restored `KGConstructionDB` to recover it. Nothing else in the migration depends
on it, and no reconciliation check references it.

---

## 2. Another company's data that leaked into CompanyId = 2

KGeCom is multi-tenant and its sales/agri modules were used by a different
business on the same database. Three tables carry that business's records under
company 2, and they explain a loose end wave 15 was left with.

### `Erp.Zone` (3 rows) and `Erp.SubZone` (3 rows) — a seed business's sales territory

| Zone | In-charge | Email |
|---|---|---|
| Dhaka Zone | Syed Ruman **Test**-Accounts Officer | w@gmail.com |
| Mymensingh | Sree Poritosh Chandra Roy — Sr. Manager (Sales & Marketing) | s.r.**seeds**71@gmail.com |
| Chandpur | Faruk Sarker — Sales Executive | faruk@gmail.com |

Sub-zones: **Mirpur Territory**, **Trishal Pouroshova**, **Matlab**.

Tanvir Constructions is a civil contractor. It has no sales zones, no territory
managers and no seed business.

**And this closes wave 15's open loop.** Wave 15 found 11 chart-of-accounts
heads that could not be migrated because their parent is not a company-2 head.
Those parents are `50625216`, `50625403`, `50625425` — and those ids are stored
on these very Zone rows. The unmigrated account names are
`1204001001 Mirpur Territory`, `1204002001 Trishal Pouroshova`,
`1204003001 Matlab` — the sub-zone names, exactly.

So the 11 "missing" accounts are the ledger heads this sales module
auto-created for its own territories. They are not Tanvir Constructions'
accounts, they carry no vouchers, and excluding them is correct rather than
merely tolerable.

### `Erp.ProductPrice` — 2 rows

Both `PriceType = 'Sale'`, created October 2024 by `BS0001` / `BS0003` — a
`BS…` user prefix, not `TCL…` — against products 23892 and 23905, in the same id
range as the phantom products waves 9, 11 and 14 each identified as test data.
Sale prices for a contractor that does not sell products. **Skipped.**

---

## 3. Abandoned test data

Each of these was investigated in its own wave and the evidence is recorded
there; this is the index.

| Source | Rows | Evidence | Wave |
|---|---|---|---|
| `dbo.ComparativeStatement(+Detail)` | 20 / 28 | Live screen shows 10 records, newest 2025-09-29, all "Pending"; specifications read `test`, `gg`, `sdsa`; 24 of 28 details have `SupplierID = 0`; 7 reference a product that does not exist; **no column in any of the 357 tables references `CSID`** | 9 |
| `Erp.StockAdjust(+Detail)` | 2 / 11 | No warehouse (`StockInfoId = 0`), `test` in the remarks, 2 of 4 lines on phantom products 23887 / 23885 | 11 |
| `Erp.OrderDeliver(+Detail)` | 3 / 1 | Three headers sharing one line, pointing at product 0, in a finished-goods sales module a contractor does not use | 11 |
| `Erp.ProductStore` | 6 (of 18) | The running ledger of the abandoned `StockAdjust` above — every row carries `Flag = 'SA'` and `ReceiveCode = SA-RM000nn`, on the same phantom products | 14 |
| `Erp.ProductPrice` | 2 | §2 above | — |
| `Erp.Zone`, `Erp.SubZone` | 3 / 3 | §2 above | — |

`Erp.ProductStore` was listed in `registry.py` as wave 14's source, on the
assumption it held opening stock. It does not.

---

## 4. Out of scope by nature, verified empty or foreign

Confirmed zero rows for CompanyId = 2, or belonging to another application:

* **Zero rows**: `Asset`, `AssetTrackingFinal`, `Erp.Demand`,
  `Erp.PaymentMaster`, `Erp.ConvertedProduct`, `Erp.StockTransfer(+Detail)`,
  `Erp.Store(+Detail)`, `MoneyReceipt*`, `dbo.BankReconciliation_OpeningBalance`,
  `dbo.Accounting_ChequeInfo`
* **Other companies' modules**: `KGRECustomer`, `KttlCustomer`, `KGRE*`
  (real-estate), `LandNLegal`, `RMPack$`
* **Scratch tables**: `T`, `TB`, `TBack`, `TBNew`, `Test`
* **Superseded by Nexora's own**: `CompanyMenu`, `CompanySubMenu`,
  `CompanyUserMenu` — replaced by `permission_manager`
* **Belongs to HRM Backend, not this migration**: `Employee`, `Department`,
  `Designation`, `PfData`, `ProcessLeave`, `PRoll_*`, `EDoc.*`. Wave 0 reads
  `dbo.Employee` to back-fill actors, but does not migrate the HRM tables.

---

## 5. Environment note

Wave 14 needed to read KGeCom's RM Stock Report, which exports only PDF, Word
and a binary `.xls`. **`xlrd` 2.0.2 was installed into `ERP Backend/.venv`** to
parse it. It is used by no migrator — only by the one-off analysis that proved
the report is ledger-derived — so it does not belong in `requirements.txt`, but
a rebuilt virtualenv will not have it if anyone repeats that analysis.

---

## 6. Corrections to earlier plan files

Recorded here rather than silently edited, because a plan file that quietly
changes its own history is worth less than one that shows its working.

**`15_WAVE12_BANK_RECONCILIATION.md` predicted wrongly.** It says *"wave 13 will
need the same bridge, because `SignatoryApprovalMap` also keys on document ids
wave 6 and wave 8 recorded only at header level"*. That turned out to be false:
`SignatoryApprovalMap.IntregratedFromId` holds a **header** id — a
`RequisitionId` or an `OrderDetailId` — both of which waves 8 and 7 mapped
directly. Wave 13 resolved every one of its 209,854 rows without touching
`journal_line_bridge.py`. The bridge remains correct and is still the only way
to reach a `JournalLine` from a `VoucherDetailId`; the prediction about who
would need it was simply wrong.

**The master plan's coverage matrix carried five stale rows** — journal, bank
and requisition still marked TODO long after they completed, plus
`Erp.ProductStore` and the four "assess per module" tables. All are corrected in
`01_MASTER_PLAN.md` as of this file's date, and the four are assessed above.

**`02_FOUNDATION.md` was still marked TODO** although every gap it lists was
closed in phase 1. Corrected, and one gap has been added to it: the missing
`ProcurementAccountingConfig`, which wave 14's live test found and which blocks
every inventory and procurement journal.

---

## Added 2026-10-02 — found by the merge's new-activity sweep

A sweep of every source table with a creation-date column (253 tables) for rows
created since 2026-08-30 found 25 with new activity. 19 feed existing waves; the
rest were already listed here (`CompanyUserMenu`, `ProcessLeave`, `Employee_Audit`,
`Designation`) except these two, which are configuration, not business data:

| Source | Rows | What it is | Why not migrated |
|---|---|---|---|
| `dbo.AdminSetUp` | 172 (3 new) | KGeCom login accounts per employee; `Remarks` appears to carry credentials | Logins live in HRM / Nexora auth. Never copy credentials between systems. |
| `Erp.RequisitionSignatory` | 414 (2 new) | Per-employee approval chains, e.g. `IntegrateWith = 'LeaveApplication'` | HR configuration; the standing decision is no signatory engine configuration (wave 13 reconstructs per-record history only). |
