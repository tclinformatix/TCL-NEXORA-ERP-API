# Wave 8 — Requisitions

Status: **DONE** (2026-08-25)
Module: `requisition` · Depends on: `inventory_master` (wave 3), `boq` (wave 7)

The largest table in the migration: **15,293 requisitions / 56,896 line items**,
spanning 2023-01-10 → 2026-08-02. This is the document every later wave hangs
off — purchase orders (wave 10), goods receipts and issues (wave 11) and the
bulk of the approval history (wave 13, 208,788 of its 209,875 rows).

---

## 1. Source profile (CompanyId = 2, measured 2026-08-25)

Every row in `Erp.Requisition` belongs to company 2 — there is no other tenant
in this table.

### Erp.Requisition — 15,293 rows

| Fact | Value | Consequence |
|---|---|---|
| `RequisitionNo` blank | 8 | need a synthetic key |
| `RequisitionNo` duplicated | 2 (`JSR.R-REQ-240213-0002`, `AWT TOWER-GREQ-250322-69`) | `requisition_no` is unique |
| max length | 27 (field allows 100) | |
| `CostCenterId` null | 0 — 54 distinct, **all** mapped by wave 2 | |
| cost centre ↔ project consistency | **54 of 54 agree** | `Requisition.clean()` will pass |
| `RequisitionBy` blank | 0 | |
| `CreatedBy` blank | 7 | fall back to `RequisitionBy` |
| `RequisitionApprovedDate` present | 7,435 | |
| `DeliveredDate` present | 37 | |
| requisitions with no line rows | 110 | |
| `ApprovalStatus` | 0 = 7,615 · 1 = 7,426 · 2 = 252 | pending / approved / rejected |
| `ApprovalStatus = 1` **and** submitted | 7,423 | 3 approved rows were never submitted |
| `IsSubmitted = 0` | 690 | |
| `IsActive = 0` | 742 | |
| `RequisitionType` | 1 = 7,672 · 2 = 7,621 | BOQ vs general — see below |

### The two misnamed columns

`FromRequisitionId` and `ToRequisitionId` are **not** requisition ids. Their
values (0, 2, 3, 4, 5, 36-41) are `Erp.StockInfo.StockInfoId` — the warehouses
wave 2 migrated:

| Value | Warehouse | Rows (from → to) |
|---|---|---|
| 3 | TCL Central Store | 15,183 of 15,293 use 3 → 3 |
| 36 | Jashore Airport | 20 |
| 2 | Kendua Netrokona | 22 |
| 37-41 | Dhaka 01, Dummy Project, Warehouse CA, Project MMC, Test Tcl Info | 27 |
| 0 | — | 1 row, no such warehouse |

This matters because `Requisition.from_store` and `to_store` are **NOT NULL**
and KGeCom appears at first glance to have no warehouse on a requisition at all.
It does; the columns are simply misnamed — the same trap as wave 5, where
`dbo.BankBranch` turned out to hold the bank *account*. All 10 ids resolve
against wave 2's `warehouses` mapping; the single `0` falls back to TCL Central
Store with a warning.

### `RequisitionType` is the budget-linkage flag

| Type | Requisitions | Line items | with `FinishProductBOMId` | without |
|---|---|---|---|---|
| 1 (BOQ) | 7,672 | 18,442 | **18,398** | 44 |
| 2 (general) | 7,621 | 38,454 | 2 | **38,452** |

It corroborates the per-line BOM id almost perfectly, but the **line** is the
authority — Nexora's invariant is enforced per line, not per header.

### Erp.RequisitionItemDetail — 56,896 rows

| Fact | Value | Consequence |
|---|---|---|
| `RTotalQty` | **0 or NULL on all 56,896** | the real quantity is `RQty` |
| `RExtraQty` | 0 throughout | nothing to migrate |
| `RQty <= 0` or NULL | 4,403 (2 of them negative) | `clean()` rejects quantity ≤ 0 |
| `RProductId` null/0 | 937 | `requisition_item` is NOT NULL |
| union of the two | **4,734** | skipped |
| **usable lines** | **52,162** | |
| of those, `IsActive = 0` | 6,482 | no equivalent state in Nexora |
| of those, `IsRejected = 1` | 966 | no per-line rejection field either |
| no unit column at all | — | unit comes from the Item master's `base_uom` |
| `Remarks` max length | 1,815 | `requisition_remarks` is a TextField |
| distinct `RProductId` | 1,521 — **all** mapped by wave 3 | |
| `FinishProductBOMId = 0` | 38,496 | → GENERAL_ITEMS |
| `FinishProductBOMId ≠ 0` | 18,400 — **all 18,400 resolve** to a real BOM row | |
| distinct BOM ids referenced | 2,522 — **all 2,522 migrated by wave 7** | zero gap |
| budget item == requisition item | 18,246 (**17,340** of them usable) | → BUDGETED_BOQ_ITEMS |
| budget item ≠ requisition item | 154 (**93** of them usable) | Nexora's `clean()` rejects this |

Dropping the 4,734 leaves **326 requisitions with no usable line** (110 of which
already had none in KGeCom).

---

## 2. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | Header status from four overlapping columns | `IsSubmitted = 0` → **DRAFT** (693) · `ApprovalStatus = 2` → **REJECTED** (252) · `ApprovalStatus = 1` → **APPROVED** (7,423) · else **SUBMITTED** (6,925). **`StatusId` is ignored** and **`RECIEVED` is never used.** |
| 2 | The 4,734 unusable lines | **Skip the lines, migrate their headers anyway.** Each skip is a `MigrationIssue` carrying its source PK. The emptied requisitions are real documents with a real requester, date and description; an empty requisition is visible and harmless, a missing one is not. |
| 2b | The 6,482 soft-deleted (`IsActive = 0`) lines — **added after the cross-application check, see section 5** | **Drop them, except the 11 that carry a purchase order.** KGeCom's own requisition screen excludes them from its total, so they are not part of what the document says. |
| 3 | `created_at` is `auto_now_add` | **Back-date it to `RequisitionDate`** with a `queryset.update()` immediately after insert. `submitted_at`, `requisition_approval_date` and `rejected_at` get the same treatment from their own source columns. |
| 4 | The 154 lines whose budget item ≠ requisition item | **GENERAL_ITEMS, flagged.** The requisition item is what was actually requested and received, and waves 10/11 reference it downstream. Dropping a budget link the old system itself contradicts is safer than rewriting what the document says was ordered. |

### Why `StatusId` is ignored

Nothing supports a reading of it. `StatusId = 4` is 100% approved (327/327) but
`StatusId = 3` is 98% *un*approved (45 of 2,405), and neither correlates with
delivery — only 36 of 15,293 rows carry a `DeliveredDate` at all, and 36 of
those sit under `StatusId = 0`. Guessing here would fabricate fulfilment state.

`RECIEVED` is therefore left to **wave 11**, which replays goods receipts and
material issues and can set it from quantities that actually exist.

### Why `created_at` must be back-dated

`Requisition` has no other field for when the requisition was raised. Without
the back-date every one of the 15,293 records claims migration day: the model's
own default ordering (`-created_at`) becomes meaningless, ageing and per-period
reporting are wrong, and wave 13 would attach approval history that predates the
record it belongs to. `auto_now_add` only fires on INSERT, so a follow-up
`update()` is the correct and only way to set it.

---

## 3. Mechanics

### One migrator, not two

A requisition and its lines migrate as **one source row**: the header plus its
line rows attached as `_lines`, fetched in a single query and grouped in memory
— the shape wave 6 used for vouchers and wave 7 for budgets. Three reasons:

1. The hash then covers the lines, so an edited quantity re-opens the parent.
2. 15,293 source rows instead of 72,189.
3. `Requisition.calculate_total_amount()` runs **once per requisition** instead
   of once per line. `RequisitionLineItem.save()` calls it on every save; at
   52,162 lines that is 52,162 redundant UPDATEs against the header.

Lines are built as model instances, validated with
`full_clean(validate_unique=False)` — so `clean()`'s type invariant and every
field rule still applies — and written with `bulk_create`. `validate_unique` is
skipped only for `(requisition, line_no)`, which the migrator assigns itself and
so cannot collide. The derived fields `save()` would compute (`line_total` and
the four status fields) are set explicitly.

### Entities and keys

| Entity | Source | Mapping key | Target |
|---|---|---|---|
| `requisitions` | `Erp.Requisition` | `RequisitionId` | `Requisition.pk` |
| `requisition_line_items` | `Erp.RequisitionItemDetail` | `ReqItemDetailId` | `RequisitionLineItem.pk` |

`locate()` matches on `requisition_no`, the natural key, so a lost mapping
re-attaches instead of duplicating 15,293 documents.

### Field map — header

| Target | Source |
|---|---|
| `requisition_no` | `RequisitionNo`; blank → `MIG-REQ-{id}`, repeats suffixed `-2` |
| `project` | `CostCenterId` → wave 2 `projects` |
| `cost_center` | `CostCenterId` → wave 2 `cost_centers` |
| `from_store` / `to_store` | `FromRequisitionId` / `ToRequisitionId` → wave 2 `warehouses`; `0` → TCL Central Store |
| `requested_by` | `RequisitionBy` |
| `created_by` | `CreatedBy`, falling back to `RequisitionBy` (7 blanks) |
| `description` | `Description` |
| `remarks` | `DeliveryNo` / `DeliveredBy` when present |
| `expected_delivery_date` | `DeliveredDate` (37 rows) |
| `required_by_date` | **null** — no source column, and `clean()` rejects a past date on create |
| `requisition_status` | decision 1 |
| `submitted_at` | `CreatedDate` where `IsSubmitted` — the only timestamp KGeCom keeps |
| `requisition_approval_date` | `RequisitionApprovedDate` |
| `requisition_approved_by` | null — no source column; **wave 13** fills it from `SignatoryApprovalMap` |
| `rejected_at` | `ModifyDate` where `ApprovalStatus = 2` |
| `total_amount` | recomputed from the migrated lines |
| `created_at` | back-dated to `RequisitionDate` |
| `priority` | `MEDIUM` — KGeCom has no priority |
| `raised_for_purchase_order` | `False` — **wave 10** sets it |

### Field map — line

| Target | Source |
|---|---|
| `line_no` | sequential within the requisition, ordered by `ReqItemDetailId` |
| `requisition_item` | `RProductId` → wave 3 `items` |
| `unit` | the item's `base_uom` — the source has no unit column |
| `requisition_quantity` | `RQty` (3 dp) |
| `unit_price` | `RUnitPrice` (3 dp) |
| `line_total` | quantity × price |
| `requisition_item_type` | BUDGETED when a migrated budget line exists **and** its `boq_item` matches; else GENERAL |
| `boq_budgeting_line` | `FinishProductBOMId` → wave 7 `budget_lines` (BUDGETED only) |
| `project_work` | the budget line's BOQ header's project work (BUDGETED only; mandatory there) |
| `requisition_remarks` | `Remarks` |
| ordered / received / issued / transferred | 0 — waves 10 and 11 own those axes |

### Decimal precision

`ModelSettings.DECIMAL_PLACES = 3`. `RQty` and `RUnitPrice` are already MSSQL
`decimal`, but both are quantised to 3 dp before `line_total` is derived, for
the same reason wave 6 and wave 7 do it: a total computed at a precision the
column cannot store drifts from what the record will display.

---

## 4. Verification

1. `Requisition` = 15,293; `requisition_no` unique; 0 failed.
2. `RequisitionLineItem` = 52,162; every one of the 4,734 skips itemised.
3. Status split matches the source recount: **693 DRAFT / 6,925 SUBMITTED /
   7,423 APPROVED / 252 REJECTED**. (DRAFT is evaluated first, so the 3 rows that
   are `ApprovalStatus = 1` but never submitted are drafts, not approvals.)
4. **17,340** lines are `BUDGETED_BOQ_ITEMS`, each with a `boq_budgeting_line`
   whose `boq_item` equals the line's `requisition_item`, and a non-null
   `project_work`. (18,246 lines have a matching BOM row, but 906 of them are
   already excluded for zero quantity or no product and never reach the
   linkage step.)
5. **34,822** lines are `GENERAL_ITEMS`, none carrying a `boq_budgeting_line`
   — 34,729 with no BOM id at all, plus the 93 usable lines whose budget item
   contradicts the requisition item.
6. Σ `line_total` ties to Σ `RQty × RUnitPrice` over the usable lines.
7. Every header's `total_amount` equals the sum of its own lines.
8. `created_at` spans 2023-01-10 → 2026-08-02, not migration day.
9. Re-run reports **0 created, 0 updated**.
10. Spot-check one requisition in the live KGeCom UI against Nexora: header,
    line count, quantities, rates, budget links.

---

## 5. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| `Requisition` | 15 293 | **15 293** | 0 | 0 |
| `RequisitionLineItem` | 56 896 | **45 691** | 11 205 | 0 |

First run 823 s; plain re-run **37.6 s / 0 created / 0 updated**.

### Verification against source

| Check | Result |
|---|---|
| Headers | 15 293 of 15 293, all `requisition_no` distinct |
| Status split | **693 DRAFT / 6 925 SUBMITTED / 7 423 APPROVED / 252 REJECTED** — matches a direct recount of the source |
| `from_store` / `to_store` null | 0 |
| `cost_center` null | 0 — all 54 agree with their project, so `clean()` passed throughout |
| `requisition_approval_date` populated | 7 409 — the other 14 APPROVED rows have no date in KGeCom either |
| Headers carrying lines | 13 973 (1 320 have no usable line) |
| `created_at` range | 2023-01-10 → 2026-08-02 Dhaka, **not** migration day |
| BUDGETED lines | 15 229, every one with a matching `boq_budgeting_line` and a `project_work` |
| BUDGETED whose budget item differs from the requisition item | **0** |
| GENERAL carrying a budget line | **0** |
| Lines with quantity <= 0 | **0** |
| Sum of `line_total` | 2 130 871 295.680 vs the source's own 3-dp total — 168.18 apart, all of it the 3-decimal quantisation of 174 four-decimal quantities |
| Sum of header `total_amount` | 2 130 871 295.680 — **identical** to the line sum |
| Line mappings vs live lines | 45 691 / 45 691, **0 orphans** |
| Re-run | 0 created, 0 updated |

### Skips and warnings

| Count | Reason |
|---|---|
| 6 471 | line soft-deleted in KGeCom (excluded from its total there) — decision 2b |
| 3 797 | line quantity zero or negative — `clean()` rejects it |
| 937 | line has no resolvable item — `requisition_item` is NOT NULL |
| 742 | source requisition inactive; no equivalent state in Nexora |
| 93 | budget item differs from the requisition item, so the line is GENERAL |
| 11 | soft-deleted **but carries a purchase order**; kept for wave 10 |
| 2 | unknown store id (`0`); used TCL Central Store |

### Cross-application check — and what it caught

17 approved requisitions were read off the live KGeCom
`Approved Requisition List` and compared to Nexora. **The first pass matched 16
of 17.** The failure was decisive:

```
PMP GZP-GREQ-260729-118     KGeCom 4,020.00     Nexora 8,200.00
```

Nine lines in the source; four are `IsActive = 0`, each stamped with a
`ModifyDate` from the same afternoon — someone edited the requisition and
removed them. **KGeCom keeps them as tombstones and leaves them out of the
total.** The migration was including them.

That is **6 482 lines worth 1 325 932 164 — 38% of the requisition value —
across 2 528 requisitions.** Worse than a wrong number: those lines would have
been live demand that waves 10 and 11 could raise purchase orders and goods
receipts against. Decision 2b followed, and the 11 lines that already carry a
purchase order are kept so wave 10's chain survives.

After the correction, **17 of 17 match to the cent.**

No count would have found this. Every tally tied on the first run — 15 293
headers, 52 162 lines, 0 failed, money reconciled against the source. It took
opening the actual screen, which is what instruction 8 is for.

### Four bugs found and fixed

**Rounding mode (waves 6, 7 and 8).** Python's `Decimal.quantize` defaults to
ROUND_HALF_EVEN; Nexora's own models round HALF_UP explicitly, and so does
MSSQL's `ROUND`. Ten quantities sat exactly on a half and landed a thousandth
below what Nexora itself would have stored. Fixed centrally in
`base/quantities.py`; wave 7 corrected 9 rows, wave 8 corrected 13, wave 6 was
unaffected (its amounts are already at 3 dp) and its trial balance re-verified
unchanged.

**A line-only change was detected and then discarded.** The source hash covers
`_lines`, so an edited quantity did re-open its requisition — but every *header*
field then compared equal, `changed` came back empty, and the row recorded as
unchanged without `sync_lines` ever running. `diff()` now appends a sentinel
when the stored line count or total no longer matches the source.

**Renumbering collided with rows not yet deleted.** Removing a line renumbers
the survivors, and `unique_together (requisition, line_no)` rejects a survivor
moving into a slot still occupied. Stale lines are now deleted first, then every
survivor's `line_no` is offset by 100 000 before renumbering — adding a constant
to all of them cannot create a duplicate.

**Mappings outlived their rows.** Deleting a line left its `MigrationMap` entry
pointing at nothing, and wave 10 resolves
`PurchaseOrderDetail.RequisitionItemDetailId` through that table — it would have
attached a purchase order to a line that no longer exists. Mappings are now
forgotten as the line is deleted, and `post_migrate` sweeps any orphan left by
an earlier run, so the condition is self-healing rather than something to
remember.

### Performance

The first live attempt ran at **~1 requisition/second** — four hours. The target
Postgres is remote, so the cost is round trips, and roughly seven per line were
provably redundant. Removing them — never the validation — brought it to
**~16/second**:

* `full_clean(exclude=...)` for foreign keys the migrator already holds as
  instances. `Model.clean()` still runs in full and its errors are never
  filtered by `exclude` (`django/db/models/base.py:1653`), so the budget-linkage
  invariant is enforced exactly as before.
* `validate_unique=False` where the migrator assigns the key itself.
* `MappingStore.record_many()` — one `bulk_create(update_conflicts=True)`
  instead of 104 000 round trips.
* Header totals summed in Python and folded into the same batched UPDATE as the
  `created_at` back-date.

---

## 6. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled both source tables; asked and answered the four open questions | Plan written |
| 2026-08-25 | Built the header+lines upsert migrator and wave orchestrator; registered `requisition` | Dry run 15 293 headers / 52 162 lines, 0 failed |
| 2026-08-25 | First live attempt | ~1 row/s — stopped, reset, removed ~7 redundant queries per line |
| 2026-08-25 | Live run | 15 293 headers + 52 162 lines, 0 failed, 823 s |
| 2026-08-25 | Rounding-mode fix (`base/quantities.py`) + `--refresh` | 13 line items corrected; sum of `line_total` now matches the source rounded the same way |
| 2026-08-25 | Cross-checked 17 requisitions against the live KGeCom UI | **16/17** — exposed the soft-deleted-line defect |
| 2026-08-25 | Decision 2b + `--refresh` | 6 471 lines dropped, 11 kept for their POs; 45 691 lines |
| 2026-08-25 | Re-checked the same 17 | **17/17 to the cent** |
| 2026-08-25 | Idempotency + mapping audit | 0 created / 0 updated; 45 691 mappings for 45 691 lines, 0 orphans |

---

## Correction — 2026-08-25, found by wave 10

Wave 10's cross-check against the live KGeCom screens exposed a rounding-order
defect **shared by waves 6, 7, 8 and 10**, and in doing so re-diagnosed a
number this plan had already recorded and explained away.

Section 5 above reports the line sum as *"168.18 apart, all of it the 3-decimal
quantisation of 174 four-decimal quantities"* — treated as unavoidable. It was
not. The migrator quantized the quantity **and** the rate to 3 decimals before
multiplying; KGeCom multiplies at full precision. The 168.18 was the defect, not
a rounding floor.

KGeCom's own requisition screen settles it. `JLB-REQ-250917-8677`, line 1:

```
0.5715 Nos  x  350,000.000     KGeCom shows  200,025.00
                                Nexora stored 200,200.000
```

`0.5715` rounded to `0.572` and then multiplied is **175 Taka wrong on a single
line**. Five more requisitions were checked against the live screen and all five
showed the full-precision figure — `0.0455 x 97 400 = 4 431.70`,
`0.3342 x 209 500 = 70 014.90`, `0.3953 x 60 000 = 23 718.00`,
`0.0559 x 94 000 = 5 254.60`, `0.2333 x 15 000 = 3 499.50`.

**174 of the 56 896 lines** carry a quantity finer than 3 decimals. Fixed
centrally in `base/quantities.product()`, which multiplies at source precision
and quantizes once. `requisition_quantity` and `unit_price` still store 3 dp —
the columns hold no more — so those lines now show a total that is not exactly
their own displayed quantity times their own displayed price. That is the
deliberate trade: the quantity cannot be represented, the money can, and the
money is what anyone reconciles.

**A second fix went in alongside it.** `_apply_derived` recomputed `line_total`
from the stored 3-dp values on every update, which would have undone the
correction on the next run; and it reset `order_status`, `receive_status`,
`issue_status` and `transfer_status` to their unfulfilled values every time a
line changed. Wave 10 owns `order_status` and wave 11 owns the other three, so a
later price correction would have silently un-ordered a line that has a purchase
order against it. Those four are now set **on creation only**
(`_apply_start_state`), and `line_total` is never re-derived.

### Why the original verification did not catch it

Every money check in section 5 compared Nexora against *the source rounded the
same way the migrator rounded it*. That proves the migrator is self-consistent
and nothing more. The 17-of-17 UI cross-check was the right kind of test and did
pass — none of those 17 requisitions happened to contain one of the 174 lines.
The lesson is the one already in `99_RUNBOOK.md` §5, sharpened: **compare
against the old application's arithmetic, not against your own reading of the
old application's data**, and choose cross-check samples that include the known
awkward rows, not just a spread of dates.

### Two fields this wave had to stop owning

The corrective `--refresh` above exposed a second class of defect: **wave 8 was
overwriting state that later waves own.**

`raised_for_purchase_order` is seeded `False` here because when a requisition is
created no purchase order exists. It was not in `update_exclude`, so the refresh
reset all **267** requisitions wave 10 had correctly flagged back to `False`.
It and `purchase_order_no` are now excluded from updates — seeded at creation,
owned by wave 10 from then on.

The same reasoning applies to `order_status`, `receive_status`, `issue_status`
and `transfer_status`, which `_apply_derived` reset on every line edit. They are
now set once, on creation, by `_apply_start_state`.

The general rule this wave now follows: **a migrator writes a field on creation
and then leaves it alone if a later wave is the authority on it.** Otherwise
re-running an earlier wave silently undoes a later one, and because both runs
report success, nothing says so.

### Corrected totals

| | Before | After | Source at full precision |
|---|---|---|---|
| Σ `line_total` | 2 130 871 295.680 | **2 130 871 127.525** | 2 130 871 127.525 |

`Σ total_amount` equals `Σ line_total` exactly, and **0** of 15 293 headers
disagree with their own lines. The line the live screen was checked against —
`ReqItemDetailId` 52331 — now reads **200 025.000** against KGeCom's
`200,025.00`.
