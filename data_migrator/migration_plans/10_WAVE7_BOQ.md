# Wave 7 — BOQ and budgeting

Status: **DONE** (2026-08-25)
Module: `boq` · Depends on: `project_cost_center` (wave 2), `inventory_master` (wave 3)

Old `Erp.OrderMaster` is what the KGeCom menu calls the **Project Division
List** — a work package under a cost centre. Wave 2 already migrated those 191
rows to `ProjectWorks`. Wave 7 migrates what hangs off them: the BOQ itself
(`Erp.OrderDetail`) and the material budget behind each BOQ line
(`Erp.FinishProductBOM`).

---

## 1. Source profile (CompanyId = 2, measured 2026-08-25)

| Source | Rows | Target |
|---|---|---|
| `Erp.OrderMaster` | 191 | `BOQHeader` |
| `Erp.OrderDetail` | 2 902 | `BOQHeaderLineItem` |
| `Erp.FinishProductBOM` | 4 570 in scope (+8 orphans) | `BOQBudgetingHeader` / `BOQBudgetVersion` / `BOQBudgetingLine` |

### OrderMaster

| Fact | Value |
|---|---|
| Rows | 191, across 47 cost centres |
| `Status = 1` / `Status = 0` | 90 / 101 |
| `IsActive = 0` | 15 |
| `OrderNo` blank | 0 — max length 22 (field allows 50) |
| `OrderNo` duplicated | 1 — `TST-260704-2` on OM 215 and 217 |
| `CustomerPONo` blank | 0 — max length 65; holds the **division title**, not a PO number |
| Date range | 2023-07-05 → 2026-07-29 |

### OrderDetail

| Fact | Value | Consequence |
|---|---|---|
| Rows | 2 902 | |
| `ProductId` null/0 | **2 902 — all of them** | BOQ lines are free-text scope descriptions, not catalogue items. `item_name` stays null. |
| `Amount = 0` | 2 712 | but `Qty × UnitPrice ≠ 0` on 2 350 of them |
| `abs(Amount − Qty×UnitPrice) > 0.01` | 2 350 — **exactly** the set above | On all 190 rows where `Amount` is populated it already equals `Qty × UnitPrice`. So recomputing is not a judgement call: it is lossless and recovers 2 350 costs the column never stored. |
| `Qty = 0` | 33 |
| `UnitPrice = 0` | 360 |
| `UnitId` null/0 | 53 | `BOQHeaderLineItem.unit` is NOT NULL — needs a fallback |
| `BOQReference` populated | 928 (max length 94) | → `reference_to_client_BOQ` (200 chars) |
| `BOQItemName` blank | 2 (max length 537) | → `description` (TextField) |
| `JobOrderNo` distinct | **1 479 of 2 902** | see decision 2 |
| `(OrderMasterId, JobOrderNo)` distinct | **2 844 of 2 902** | not unique even within one division |
| `IsActive = 0` | 117 |
| `Comsumption ≠ 0` | 0 — the column is dead on this table |

### FinishProductBOM

| Fact | Value | Consequence |
|---|---|---|
| Rows joining an in-scope OrderDetail | 4 570 | |
| Orphans | 8 (OrderDetailId 79, 83, 84 — no such detail row) | skipped, itemised |
| Distinct `OrderDetailId` | **738** | ⇒ 738 budget headers + 738 versions |
| `CalculationUnit` | **0 on all 4 570** | unit must come from `Erp.Product.UnitId` |
| `RProductFK = 0` | 21 | unresolvable; `boq_item` is NOT NULL ⇒ skipped |
| All other `RProductFK` | 1 168 distinct, **all** map to migrated Items | |
| All product `UnitId` | 53 distinct, **all** map to migrated UoM | |
| `Consumption ≠ 0` | 33 | the column **does** exist — the legacy migrator hard-coded 0 |
| `RProcessLoss`, `COGS`, `SupplierId`, `FProductFK` | always 0 | nothing to migrate |
| `UnitPrice = 0` | 53 |
| Duplicate `(OrderDetailId, RProductFK)` | 111 groups | same item budgeted twice on one line; no unique constraint in Nexora, keyed by `BOM.ID` |
| `IsActive = 0` | 190 |
| `Status = 2` / NULL | 695 / 3 875 | meaning undocumented — see decision 4 |

---

## 2. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | `BOQHeader.status` — Nexora offers only draft / pending / approved | **`Status=1` → approved (90), `Status=0` → draft (101), `IsActive=0` → draft.** Mirrors wave 2's reading of the same column. The 15 inactive divisions are already `cancelled` on their `ProjectWorks`, so the cancellation survives on the parent, where Nexora can express it. |
| 2 | `BOQHeaderLineItem.code` is unique but `JobOrderNo` is not | **Keep `JobOrderNo`, suffix repeats `-2`, `-3` …**, deterministic by `OrderDetailId`. Same precedent wave 2 set for the duplicated `OrderNo` on `project_work_id`. The legacy migrator wrote `code = JobOrderNo` raw and would have failed on 1 423 rows. |
| 3 | `IsActive = 0` soft-deletes (15 OM / 117 OD / 190 BOM) | **Migrate all; flag deleted where the model allows.** Budget headers and versions for dead BOM rows get `status='deleted'` — a state Nexora does model. Dead BOQ lines are migrated and itemised as warnings, because `BOQHeaderLineItem` has no such field. Source and target counts then tie exactly. |
| 4 | Budget status, given `FinishProductBOM.Status = 2` is undocumented | **Inherit the BOQ header's status**: approved where the parent `OrderMaster.Status = 1`, else draft; `deleted` where `IsActive = 0`. Refuses to guess at an undocumented code, and keeps a budget from reading *approved* under a *draft* BOQ. |
| 5 | Which BOQ lines get a budget? | Only the **738** that actually have BOM rows. `BOQBudgetingHeader.boq_header_line` is the model's own grain; inventing 2 164 empty budgets would be noise. |
| 6 | `estimated_cost` when `Amount = 0` | **Recompute `Qty × UnitPrice`.** Proven lossless above — every populated `Amount` already equals it. |

---

## 3. Mechanics

### Entities and keys

| Entity | Source | Mapping key | Target key |
|---|---|---|---|
| `boq_headers` | `Erp.OrderMaster` | `OrderMasterId` | `BOQHeader.pk` |
| `boq_line_items` | `Erp.OrderDetail` | `OrderDetailId` | `BOQHeaderLineItem.pk` |
| `budget_headers` | `Erp.OrderDetail` (those with BOM) | `OrderDetailId` | `BOQBudgetingHeader.pk` |
| `budget_lines` | `Erp.FinishProductBOM` | `ID` | `BOQBudgetingLine.pk` |

`BOQBudgetVersion` is not mapped separately — exactly one version (`version_no=1`)
exists per budget header, and it is reached through the header.

### Header ↔ ProjectWork

`BOQHeader` carries `unique_together (project, project_work)` and wave 2 made
**one `ProjectWorks` per `OrderMaster`**, so the pair is unique by construction.
`locate()` therefore matches on `project_work`, not on `code` — a header whose
`OrderNo` was edited in KGeCom is then updated rather than duplicated.

`code = OrderNo`, with the same `-2` de-duplication wave 2 applied, so
`TST-260704-2` does not collide.

### Field map — `BOQHeaderLineItem`

| Target | Source |
|---|---|
| `boq_header` | via `OrderMasterId` → `boq_headers` mapping |
| `code` | `JobOrderNo`, de-duplicated |
| `description` | `BOQItemName` (fallback `Item {OrderDetailId}`) |
| `reference_to_client_BOQ` | `BOQReference` |
| `unit` | `UnitId` → wave 3 `units` mapping, fallback `UNSPECIFIED_UNIT` |
| `quantity` / `rate` | `Qty` / `UnitPrice` |
| `estimated_cost` | `Qty × UnitPrice` |
| `item_name` | null — `ProductId` is null on every row |
| `work_breakdown` | null — no source; `WorkBreakdown` is empty in the target |

### Field map — budget

| Target | Source |
|---|---|
| `BOQBudgetingHeader.boq_header_line` | the migrated line item |
| `.title` | `Budget — {description}`, truncated to 100 |
| `.status` | decision 4 |
| `.created_by` | `EmployeeResolver` on the earliest BOM row's `CreatedBy` |
| `.vat` | 0 — not recorded in KGeCom |
| `BOQBudgetVersion` | `version_no=1`, status mirrors the header, `description` names the source |
| `BOQBudgetingLine.boq_item` | `RProductFK` → wave 3 `items` |
| `.unit` | `Erp.Product.UnitId` → wave 3 `units` |
| `.planned_quantity` / `.planned_rate` | `RequiredQuantity` / `UnitPrice` |
| `.planned_cost` | quantity × rate |
| `.consumption` | `Consumption` — **the column exists**; the legacy migrator wrote 0 |
| `.boq_item_type` | `raw_material` |

### Decimal precision

`ModelSettings.DECIMAL_PLACES = 3`, `DECIMAL_MAX_DIGIT = 18`. `Qty` and
`UnitPrice` are MSSQL `float`, so every value is quantised to 3 dp **before**
`planned_cost` / `estimated_cost` is derived — the same discipline wave 6 needed
after four journal entries drifted by 0.001. Max observed `Amount` is
1 439 401 480.5, well inside 18 digits.

### Employees

BOM `CreatedBy` is 40 % free text (`Anisul Haque`, `Palash?Roy`,
`Engr. Imran Islam`). `EmployeeResolver` handles code → row-id → name →
system-employee fallback. `created_by` is NOT NULL on both budget models, so the
fallback is required rather than optional there.

### Countermeasures for what the legacy migrator got wrong

| Legacy bug | Fix |
|---|---|
| `code = JobOrderNo` on a unique column | de-duplicating counter (decision 2) — would have failed 1 423 rows |
| "`Comsumption` does not exist on FinishProductBOM" | it does, spelled `Consumption`; 33 rows carry a real value |
| `estimated_cost = Amount or Qty×Price` | always recompute; `Amount` is 0 on 2 712 rows |
| `_get_unit` falls back to `UnitOfMeasure.objects.first()` | an explicit, named `UNSPECIFIED_UNIT`, and the row is warned |
| `_get_employee` falls back to `EmployeeModelSnapshot.objects.first()` | `EmployeeResolver` + the migration system employee |
| Reads mapping JSON from `MAPPING_FOLDER_PATH` | `MappingStore` (DB-backed), per instruction 7 the JSON is an export |
| create-only (`if has_x: skip`) | `UpsertMigrator` hash/diff/update |

---

## 4. Verification

1. `BOQHeader` = 191; every one linked to a distinct `ProjectWorks`.
2. `BOQHeaderLineItem` = 2 902; all codes unique; 2 350 rows carry a non-zero
   `estimated_cost` that `Amount` did not have.
3. `BOQBudgetingHeader` = `BOQBudgetVersion` = 738.
4. `BOQBudgetingLine` = 4 570 − 21 unresolvable = 4 549.
5. Σ `planned_cost` per budget header ties to
   Σ `RequiredQuantity × UnitPrice` in KGeCom for the same `OrderDetailId`.
6. Re-run reports **0 created, 0 updated**.
7. Spot-check one division in the old ERP UI against Nexora: header title, line
   count, quantities, rates.

---

## 5. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| `BOQHeader` | 191 | **191** | 0 | 0 |
| `BOQHeaderLineItem` | 2 902 | **2 902** | 0 | 0 |
| `BOQBudgetingHeader` | 738 | **738** | 0 | 0 |
| `BOQBudgetVersion` | — | **738** | — | — |
| `BOQBudgetingLine` | 4 570 | **4 549** | 21 | 0 |

First run 233.0 s; re-run **8.7 s / 0 created / 0 updated / 3 831 unchanged**.

### Verification against source

| Check | Result |
|---|---|
| `BOQHeader` ↔ distinct `ProjectWorks` | 191 ↔ 191, no duplicate codes |
| Header status | 88 approved / 103 draft (90 `Status=1` less the 2 that are also `IsActive=0`) |
| Line codes unique | 2 902 distinct of 2 902 |
| Lines with no unit | 0 |
| `reference_to_client_BOQ` populated | 928 — exactly the source's 928 non-blank `BOQReference` |
| Σ `estimated_cost` | 2 257 638 274 856.536 vs the source's own 3-dp total **2 257 638 274 856.536561** — 0.0006 apart |
| Σ `planned_cost` | 6 026 559 403.508 vs source 3-dp total **6 026 559 403.5099** — 0.002 apart |
| Budget headers with >1 version | 0 |
| Budget lines whose version's header ≠ their own header | 0 |
| Non-zero `consumption` | 32 — the 33rd is BOM 23182, one of the 21 skipped |
| Re-run | 0 created, 0 updated |

Both sums differ from the source's **full-precision** total by 1.57 and 54.12,
and that gap is the 3-decimal quantisation, not error: 105 quantities and 5
rates carry more than 3 decimals (`15.8862876254181` m³ of concrete is spurious
precision from a `float` column). `quantity` and `rate` are stored at 3 dp, so
`estimated_cost` **must** equal the stored values multiplied together or the BOQ
would not add up on screen. Measured against the source rounded the same way,
both totals agree to well under one storable unit.

### Skips and warnings

| Count | Reason |
|---|---|
| 190 | BOM row soft-deleted in KGeCom — migrated, warned (decision 3) |
| 117 | BOQ line inactive; `BOQHeaderLineItem` has no such state, so the run report is the record |
| 53 | line saved with `UnitId = 0`; given KGeCom's own N/A BOQ unit |
| 21 | BOM row with `RProductFK = 0` — no item was ever chosen, `boq_item` is NOT NULL |
| 15 | inactive division migrated as draft |
| 8 | BOM rows pointing at an `OrderDetail` outside company 2 |
| 1 | BOM author `Asraful Alam` unresolvable by name → migration system employee |

21 of the 191 divisions have **no** BOQ lines at all in KGeCom, which is why
only 170 headers have children. Confirmed against the source.

Only 5 budgets are `deleted` — those are the ones where *every* BOM row is
soft-deleted. The other 185 dead rows sit under live budgets and are warned
individually, since `BOQBudgetingLine` has no status field.

### Cross-application check (old ERP UI → Nexora)

`Budget & Estimating` for `OrderDetailId = 42887`
(`/Procurement/PackagingSalesOrderBOM?companyId=2&orderDetailId=42887`),
BOQ item `BOQI-SN2S-0726-00014` "Floor Slab Shutter" on division
`SN2S-250515-1`, project *Senaneer2 (Sylhet)*:

| | Old ERP | Nexora |
|---|---|---|
| Budget lines | 7 | 7 |
| Total quantity | 86 053.0000 | 86 053.000 |
| Total price | 10 596 366.00 | 10 596 366.00 |

Every line matches item, quantity, unit, rate and extended cost.

The `BOQ Item List` screen also settled decision 6 independently: it displays
**Total Price = Qty × Unit Price** rather than the stored `Amount`. The old
application computes the figure at render time and never writes it back, which
is why the column is 0 on 2 712 rows and why recomputing is the faithful
reading, not a repair.

### Two bugs found and fixed

**`EmployeeResolver` cached the fallback.** `resolve(x)` returning None cached
that None, so a later `resolve(x, required=True)` handed back the cached None
instead of the system employee — and `created_by` is NOT NULL. Four budget
headers hit an IntegrityError on the first live run. The cache now holds the
lookup result only and the fallback is applied after it. This is a **central**
fix: every migrator that probes before requiring was exposed to it. The four
recovered on re-run, which is what the upsert design is for.

**Dry runs under-reported budget lines.** `sync_lines` only ran from `create()`,
which a dry run never calls, so the dry run showed 0 lines — the same shape of
blind spot wave 6 had with its balancing plugs. Line resolution is now a
separate `line_fields()` that the dry run exercises without writing; it
predicted 4 549 created / 21 skipped, and the live run produced exactly that.

### Source snapshot is stale

Spot-checking the live ERP surfaced BOQ items (`OrderDetailId` 62920-62929,
`Shadhinata Tower 2`, `Motijheel Children's Park`) that **do not exist in the
local `KGConstructionDB` restore at all**. The local copy stops around
**2 August 2026**:

| Table | Local max id | Local max created |
|---|---|---|
| `Erp.OrderDetail` | 42 921 | 2026-07-29 |
| `Erp.OrderMaster` | 223 | 2026-07-29 |
| `Erp.FinishProductBOM` | 74 410 | 2026-08-01 |
| `Voucher` | 838 018 | 2026-08-02 |

This does not invalidate anything migrated — it is exactly the case the upsert
design exists for. A fresher restore replayed through the same command creates
the new rows and updates the changed ones. It does mean **a final restore is
needed at cutover**, and every wave re-run then, not just wave 7.

---

## 6. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled the three source tables; asked and answered the four open questions | Plan written |
| 2026-08-25 | Built header / line / budget upsert migrators + wave orchestrator; registered `boq` | Dry run 3 831 rows + 4 549 budget lines, 0 skipped, 0 failed |
| 2026-08-25 | First live run | 3 827 created, 4 520 budget lines, **4 failed** on `created_by` NOT NULL |
| 2026-08-25 | Fixed `EmployeeResolver` fallback caching; re-ran | 4 recovered, 29 lines, **0 failed** |
| 2026-08-25 | Idempotency + reconciliation + old-ERP cross-check | 0 created / 0 updated; totals tie to the source's own 3-dp figures; budget 42887 matches the old screen to the cent |
| 2026-08-25 | Wave 8 exposed a rounding-mode defect shared by waves 6-8; fixed centrally in `base/quantities.py` and re-ran with `--refresh` | **9 BOQ rows corrected.** Python's `Decimal.quantize` defaults to ROUND_HALF_EVEN; Nexora's own models round HALF_UP. Wave 6 was unaffected (0 updated, trial balance still ties exactly) |

---

## Correction — 2026-08-25, found by wave 10

Wave 10's cross-check against the live KGeCom screens exposed a rounding-order
defect **shared by waves 7, 8 and 10**: the migrators quantized each factor to
3 decimals *before* multiplying, while KGeCom carries finer values and
multiplies at full precision.

| Affected here | Rows | Worst single line |
|---|---|---|
| `BOQHeaderLineItem.estimated_cost` | **110** of 2 902 | 47.60 (`4.0446 x 118 997.355`) |
| `BOQBudgetingLine.planned_cost` | **19** of 4 549 | 36.80 (`4.0446 x 92 000`) |

Fixed centrally in `base/quantities.product()`, which multiplies at source
precision and quantizes once. The stored quantity and rate are still 3 dp —
Nexora's columns hold no more — so a line whose source quantity is finer will
show a cost that is not exactly its own displayed quantity times its own
displayed rate. That is the deliberate trade: the quantity cannot be
represented, the money can, and the money is what is reconciled.

**A second bug surfaced while fixing the first.** The budget migrator's
`diff()` compared header fields only, and `sync_lines()` ran only from
`apply_update()` — so a line-only correction was detected by the hash and then
discarded, and the first `--refresh` reported *0 budget lines updated* when 19
were wrong. This is the identical defect wave 8 found and fixed with a
`LINES_CHANGED` sentinel; the budget migrator now carries the same sentinel and
resolves each line exactly once onto `payload['_resolved']`.

### Corrected totals

| | Before | After | Source at full precision |
|---|---|---|---|
| Σ `estimated_cost` | 2 257 638 274 856.536 | **2 257 638 274 854.869** | 2 257 638 274 854.869 |
| Σ `planned_cost` | 6 026 559 403.508 | **6 026 559 349.387** | 6 026 559 349.387 |

Both now agree with the source **exactly**, where before each was verified only
against the source rounded the same wrong way — a self-consistency check, which
is precisely what section 5 of `99_RUNBOOK.md` warns is not proof.
