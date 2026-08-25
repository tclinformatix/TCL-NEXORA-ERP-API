# Wave 10 — Purchase orders

Status: **DONE** (2026-08-25)
Module: `purchase_order` · Depends on: `requisition` (wave 8), which brings `supplier` (wave 4), `inventory_master` (wave 3) and `boq` (wave 7) with it

`Erp.PurchaseOrder` (+ `Erp.PurchaseOrderDetail`) → `RequisitionRaisedForPO` +
`PurchaseOrder` + `PurchaseOrderLineItems`.

Small in row count and large in consequence: **2 607 of wave 11's goods
receipts hang off 217 of these 367 purchase orders**, and every one of the
2 826 GRN lines resolves through `Erp.MaterialReceiveDetail.PurchaseOrderDetailFk`
to a PO line this wave creates. A PO line dropped here is a GRN that cannot be
replayed there.

---

## 1. Source profile (CompanyId = 2, measured 2026-08-25)

| Source | Rows | Target |
|---|---|---|
| `Erp.PurchaseOrder` | 367 | `PurchaseOrder` (+ 271 `RequisitionRaisedForPO`) |
| `Erp.PurchaseOrderDetail` | 770 (715 active) | `PurchaseOrderLineItems` |

### Headers

| Fact | Value |
|---|---|
| `PurchaseDate` range | 2025-03-12 → 2026-08-01 |
| `CreatedDate` range | 2025-12-13 → 2026-08-01 — the module went live in Dec 2025 and earlier orders were back-dated |
| `PurchaseOrderNo` | 367 rows, **367 distinct**, 0 blank, max length 13 (`PO-260801-367`) |
| `Status` | 0 = 78, 1 = 280, 2 = 9 |
| `IsCancel = 1` | 11 |
| `IsActive = 0` | 14 (excluding the cancelled) |
| `IsHold = 1` | 1 |
| `SupplierId` | 66 distinct, **365 of 367 resolve to `Erp.Vendor`**, 2 null |
| `RequisitionId` | 363 populated, **all 363 resolve**, 271 distinct requisitions |
| `TermsAndCondition` | populated on all 367, 166 distinct HTML blocks |
| `DeliveryAddress` | 360 populated, 7 blank |
| `Remarks` | 95 populated |
| `DeliveryDate` | 366 populated; 15 fall *before* their `PurchaseDate` |
| `EmpId` | populated on all 367, 24 distinct, **all 24 resolve to a snapshot employee** |

**Dead columns** — zero non-default values across all 367 rows:
`DemandId`, `OrderMasterId`, `LCId`, `LCHeadGLId`, `PINo`, `VendorReferenceNo`,
`ModeOfPurchaseId`, `Days`, `FreightCharge`, `OtherCharge`, `TDSDeduction`,
`TotalDiscount`, `LCValue`, `PremiumValue`, `ProductOriginId`, `CountryId`,
`ShippedBy`, `PortOfLoading`, `PortOfDischarge`, `FinalDestinationCountryFk`,
`IsOpening`. `PurchaseOrderStatus` is the string `'Draft'` on every row and
`CompletionStatus` is `0` on every row — both are vestigial; the live status is
`Status`.

### Lines

| Fact | Value |
|---|---|
| Rows | 770; 715 active, 55 soft-deleted |
| `ProductId` unresolved | **0** — all 189 distinct products migrated in wave 3 |
| `UnitId` | **NULL or 0 on all 770** — the unit has to come from the item, exactly as in wave 8 |
| `PurchaseAmount` vs `PurchaseQty × PurchaseRate` | **0 mismatches** |
| `PurchaseQty <= 0` | 27 · `PurchaseRate <= 0` | 1 |
| `RequisitionItemDetailId` | 766 resolve, 4 null |
| ...of those, pointing at a soft-deleted requisition line | 14 — the 11 lines wave 8 deliberately kept |
| ...pointing at a requisition line wave 8 could not migrate | 5 (3 source lines, all `RQty = 0`) |
| `FinishProductBOMId` | **never populated** — the budget link comes through the requisition line, not the PO |
| Duplicate `(PO, product)` among active lines | 58 — line identity is the detail id, never the item |
| `IsVATIncluded = 1` | 140, but `VATAddition`, `VATAmount`, `ProductDiscount`, `QCRate`, `DemandRate` are **0 on every row** — a flag with no money behind it |
| Sum of `PurchaseAmount` | 622 502 260.335 (active lines only: 571 881 955.885) |
| Rates with more than 3 decimals | 15 |

### What the live ERP shows

`Purchase Order List` (`/Procurement/PackagingPurchaseOrderList`), read on
2026-08-25. Its own status filter is the authority on what `Status` means:

```
0 = Draft      1 = Submitted      2 = Closed
```

and its payment filter decodes `SupplierPaymentMethodEnumFK`:

```
1 = Cash (84)   2 = Credit (279)   3 = LC (0)   4 = Cheque (4)
```

There is **no approval step for purchase orders anywhere in KGeCom** — of the
209 875 `SignatoryApprovalMap` rows, not one has `TableName = 'PurchaseOrder'`.
Wave 13 has nothing to add here.

The live list's newest order is `PO-260824-445`; the local restore stops at
`PO-260801-367`. That gap is the stale restore, not a defect — see
`99_RUNBOOK.md` §4.

---

## 2. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | What does KGeCom's **Submitted** become? | **`APPROVED`.** Draft → `DRAFT`, Closed → `CLOSED`. 200 of the 280 Submitted orders already have goods receipts against them, so they must be at least approved for wave 11's GRNs to stand. Wave 11 then advances the received ones to `PARTIALLY_RECEIVED` / `FULLY_RECEIVED` from quantities that exist. |
| 2 | Keep KGeCom's PO number or generate Nexora's? | **Keep `PO-260801-367`.** Same call wave 8 made for `requisition_no`: staff search by the number on the paper copy, and every cross-check becomes a direct string match. POs raised after cutover get Nexora's `TCL-PO-…` format. |
| 3 | How many `RequisitionRaisedForPO` records? | **One per requisition — 271.** Raising is the act of flagging a requisition's lines for purchase, and Nexora already allows several POs per raise. A requisition with 9 POs reads as one raise that produced 9 orders, which is what happened. Its line-item M2M gets the union of requisition lines its POs actually ordered. |
| 4 | The 25 cancelled / soft-deleted POs | **Migrate all 25.** The 11 `IsCancel` become `CANCELLED`; the 14 `IsActive = 0` keep the status their `Status` implies and are warned. Seven of the 25 carry goods receipts — a missing PO that a GRN points at is far worse than a cancelled one sitting visible in a list. |
| 5 | Soft-deleted **lines** (55) | **Skip 48, keep the 7 that carry a GRN** — the wave 8 shape exactly. KGeCom's own screen leaves deleted lines out of the order, so they are not part of what the document says; but a GRN pointing at a line that does not exist would break wave 11. |
| 6 | Lines with `PurchaseQty = 0` or `PurchaseRate = 0` (28) | **Keep them.** Unlike `RequisitionLineItem`, `PurchaseOrderLineItems` has no `clean()` rejecting zero, KGeCom displays them, and `0 × rate = 0` leaves the order total untouched. Dropping them would empty 24 purchase orders that KGeCom shows as having lines. Each is warned. |
| 7 | The 2 POs with **no supplier** | **Skip, with a recorded issue.** `PurchaseOrder.clean()` requires a supplier on any PO not generated from an RFQ, and both of these are direct. Both are drafts, both have one line, neither has a goods receipt, so nothing downstream depends on them. This is a genuine gap between the two systems, recorded rather than papered over — see §4. |
| 8 | `approved_at` / `approved_by` on the 289 APPROVED/CLOSED orders | **Left null.** KGeCom records no PO approval — no approver, no date, no signatory rows. `ModifiedDate` exists on 302 rows but means "last edited", not "approved", and wave 13 has nothing to fill these from. A null approver is honest; a guessed one is a fabricated audit trail. |
| 9 | Which date becomes `created_at`? | **`PurchaseDate`** (KGeCom's "Order Date"), at Dhaka midnight, falling back to `CreatedDate` for the one row that has neither. `PurchaseDate` is what the old list, the printed PO and the Purchase Register report all show, so it is the date anyone will search by. Nexora's `PurchaseOrder` has no separate order-date field. |
| 11 | KGeCom lets a buyer order **more** than the requisition asked for; 68 requisition lines across 45 requisitions are over-ordered, 20 of them by more than 100%. `RequisitionLineItem.clean()` forbids it. | **Cap `ordered_quantity` at the requested quantity, flag each.** The line reads FULLY_ORDERED, which is true. What was actually ordered is not lost — it is on `PurchaseOrderLineItems.ordered_quantity`, the document that records the purchase. This field tracks fulfilment *of the request* and is bounded by the request, so the 68 lines stay editable in Nexora instead of failing validation. Each cap is a `MigrationIssue` naming requested, ordered and excess. |
| 10 | Payment method (Cash / Credit / Cheque) | **Prefixed into `remarks`** as `Payment method: Credit`. Nexora's `PurchaseOrder` has no payment-terms field and neither does `Supplier`; remarks is the only place the fact survives. Flagged in §4. |

---

## 3. Field mapping

### `RequisitionRaisedForPO` — one per requisition that produced a PO

| Target | Source |
|---|---|
| `requisition_no` | wave 8's `Requisition` for `Erp.PurchaseOrder.RequisitionId` |
| `requisition_line_items` (M2M) | union of the wave 8 lines its POs' `RequisitionItemDetailId`s resolve to |
| `raise_no` | **derived deterministically**: `{prefix}-RAISE-{YYMMDD of RequisitionDate}-{old RequisitionId}`, where `prefix` is the requisition number up to its `-GREQ-` / `-REQ-` marker. The model's own generator uses `timezone.now()` and a "last row wins" serial, which would produce a different number on every run and make the record impossible to locate again. |
| `status` | all POs cancelled → `CANCELLED`; any PO `APPROVED`/`CLOSED` → `PO_APPROVED`; else `PO_CREATED` |
| `remarks` | `Raised for N purchase order(s): PO-…, PO-…` |
| `created_by` | earliest PO's `EmpId` |
| `created_at` | earliest PO's `PurchaseDate` (back-dated after insert — `auto_now_add`) |

### `PurchaseOrder`

| Target | Source | Notes |
|---|---|---|
| `po_no` | `PurchaseOrderNo` | 367 distinct; a de-dup suffix is built anyway, as waves 3, 7 and 8 all needed one |
| `company` | config | |
| `requisition` | the raise for `RequisitionId` | null on the 4 POs with no requisition |
| `source_rfq` | — | always null; wave 9 is skipped and no PO references a CS |
| `supplier` | `SupplierId` → wave 4 `Vendor` | required by `clean()`; 2 rows skipped |
| `terms_and_conditions` | exact text match against wave 4's 13 `TermsandConditions` | **81 of 367 match**; the rest keep text only |
| `terms_and_conditions_text` | `TermsAndCondition` | always written — the HTML is the contract |
| `purchaser`, `created_by` | `EmpId` → `dbo.Employee.EmployeeId` → snapshot | `CreatedBy` holds typed-in names, `EmpId` holds the real id |
| `purchase_currency`, `exchange_currency` | BDT (wave 1) | `exchange_rate` 1 |
| `subtotal`, `grand_total` | Σ line totals | equal — every tax, charge and discount column is zero in the source |
| `value_added_tax_*`, `advance_income_tax_*`, `discount_amount`, `others_*` | — | 0 |
| `status` | decision 1 + 4 | |
| `expected_delivery_date` | `DeliveryDate` ?? `PurchaseDate` ?? `CreatedDate` | NOT NULL; 1 row needs the fallback |
| `delivery_address` | `DeliveryAddress` | NOT NULL; 7 blank rows get `Not recorded in KGeCom` rather than an invented site |
| `remarks` | `Payment method: …` + `Remarks` | decision 10 |
| `po_creation_mode` | `'MIGRATED_FROM_KGECOM'` | |
| `created_at` | `PurchaseDate` | decision 9; back-dated after insert |
| `approved_at` / `approved_by` | — | null, decision 8 |

### `PurchaseOrderLineItems`

| Target | Source | Notes |
|---|---|---|
| `line_no` | sequential by `PurchaseOrderDetailId` | `unique_together (purchase_order, line_no)`; renumbering uses wave 8's +100 000 offset trick |
| `tagged_requisition_line` | `RequisitionItemDetailId` → wave 8 line mapping | null for 4 rows with no id and 5 whose requisition line wave 8 could not migrate |
| `item` | `ProductId` → wave 3 `Item` | 0 unresolved |
| `order_unit` | `item.base_uom` | the source column is null on every row |
| `ordered_quantity` | `PurchaseQty` | 3 dp, HALF_UP |
| `unit_price` | `PurchaseRate` | 3 dp, HALF_UP — 15 rates carry more precision than Nexora stores |
| `line_total` | `money(quantity × price)` | recomputed, not copied; the source's own `PurchaseAmount` agrees on all 770 |
| `description` | — | null |
| `vat_*`, `ait_*`, `discount_amount` | — | 0 — decision noted above, the VAT flag has no money behind it |
| `received_quantity`, `billed_quantity` | — | 0; **wave 11 owns these** |
| `source_comparison_award` | — | null, wave 9 skipped |

### Write-back onto wave 8's requisitions

A purchase order raised against a requisition line is a fact about that line,
and wave 8 deliberately left every line `NOT_ORDERED` for this wave to set:

| Target | Value |
|---|---|
| `RequisitionLineItem.ordered_quantity` | Σ `PurchaseQty` of the PO lines tagged to it (cancelled POs excluded) |
| `RequisitionLineItem.order_status` | derived exactly as `save()` does: 0 → `NOT_ORDERED`, ≥ requested → `FULLY_ORDERED`, else `PARTIALLY_ORDERED` |
| `Requisition.raised_for_purchase_order` | `True` for the 271 |
| `Requisition.purchase_order_no` | comma-joined PO numbers, truncated to the field's 100 characters |

---

## 4. Where Nexora cannot take what KGeCom has

| # | Gap | Countermeasure |
|---|---|---|
| 1 | `PurchaseOrder.clean()` requires a supplier on every direct PO; KGeCom allowed 2 drafts without one. | Skipped with a `MigrationIssue` each. Both are drafts with no goods receipt, so nothing downstream is affected. Relaxing a real business rule for 2 abandoned drafts would be the worse trade. |
| 2 | No payment-method field on `PurchaseOrder` or `Supplier`, though KGeCom records Cash / Credit / LC / Cheque per order and filters its list by it. | Written into `remarks` with a fixed `Payment method: ` prefix so it stays greppable and could be lifted into a real field later. |
| 3 | No order-date field distinct from `created_at`. | `created_at` is back-dated to `PurchaseDate`, which is the date every KGeCom screen and report shows. The true entry timestamp stays recoverable from `Erp.PurchaseOrder.CreatedDate`. |
| 4 | `RequisitionRaisedForPO._generate_raise_no()` uses `timezone.now()` and picks its serial from the most recently *created* row, so it is neither stable across runs nor safe under batch insert. | The migrator assigns `raise_no` itself, derived from source facts only. The model's generator is untouched for live use. |
| 5 | No PO approval trail exists in KGeCom to migrate. | `approved_at` / `approved_by` left null and the absence documented, rather than back-filling `ModifiedDate` as though it were an approval. |

| 6 | `RequisitionLineItem.clean()` rejects `ordered_quantity > requisition_quantity`; KGeCom permits over-ordering and 68 lines exercise it. | Capped at the requested quantity, each flagged (decision 11). Relaxing a live business rule to accommodate history would have cost more than the capping does — and the true figure survives on the purchase order line. |

---

## 5. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| `RequisitionRaisedForPO` | 271 requisitions | **271** | 0 | 0 |
| `PurchaseOrder` | 367 | **365** | 2 | 0 |
| `PurchaseOrderLineItems` | 770 | **720** | 50 | 0 |

First run 46.8 s; plain re-run **2.2 s / 0 created / 0 updated**.

### Verification against source

| Check | Result |
|---|---|
| Orders | 365 of 367, all `po_no` distinct; the 2 gaps are the supplier-less drafts |
| Status split | **APPROVED 280 / DRAFT 65 / CANCELLED 11 / CLOSED 9** — matches a direct recount of the source |
| Raise split | PO_APPROVED 223 / PO_CREATED 44 / CANCELLED 4 |
| `supplier`, `purchaser`, `created_by` null | **0** each |
| `delivery_address` blank | 0 (7 carry the marker) |
| `terms_and_conditions_text` null | 0 · FK matched | 81, as predicted |
| `source_rfq` / `approved_by` set | 0 / 0 — as decided |
| Lines with no `item` or no `order_unit` | **0** |
| Lines tagged to a requisition line | 712 of 720; the 8 untagged are the 4 with no source id and 4 whose requisition line wave 8 could not migrate |
| Σ `line_total` | **592 433 360.335** — equal to the source computed at its own precision, to the thousandth |
| Σ `subtotal` = Σ `grand_total` = Σ `line_total` | **all three identical** |
| Requisition lines with `ordered > requested` | **0** — 68 capped |
| Every order's own total vs its own lines | **0 mismatches** across 365 orders |
| Duplicate `(purchase_order, line_no)` | 0 · orphan `line_no >= 100000` | 0 · numbering gaps | 0 |
| Line mappings vs live lines | 720 / 720, **0 orphans**, 0 unmapped |
| **Wave 11 readiness** | **468 of 468** GRN-referenced PO lines present; **217 of 217** GRN-referenced orders present |
| Write-back | 267 requisitions flagged, 633 requisition lines carry an ordered quantity (579 FULLY_ORDERED, 54 PARTIALLY_ORDERED, 0 inconsistent) |
| `created_at` range | 2025-03-12 → 2026-08-01 Dhaka, **not** migration day |
| Re-run | 0 created, 0 updated |

### Skips and warnings

| Count | Reason |
|---|---|
| 48 | line soft-deleted in KGeCom (excluded from the order there) |
| 24 | line has zero quantity or rate — **kept**, per decision 6 |
| 15 | source rate finer than 3 decimals; `unit_price` rounded, `line_total` kept exact |
| 14 | source order soft-deleted; no equivalent state in Nexora |
| 7 | line soft-deleted **but carries a goods receipt**; kept for wave 11 |
| 7 | no delivery address in KGeCom; used a marker |
| 4 | requisition line was not migrated; PO line left untagged |
| 2 | purchase order has no supplier; Nexora requires one on a direct PO |
| 1 | source order on hold; no equivalent state in Nexora |

### Cross-application check — and what it caught

19 orders were read off KGeCom's own `Purchase Order By Requisition` screen,
spread across the whole id range and every status. **18 matched to the cent on
both line count and grand total.** The nineteenth did not:

```
PO-260311-142      KGeCom 149,998.42      Nexora 149,991.652
```

Two lines, both with rates finer than 3 decimals:

```
17 360 x 7.632400000   full precision 132 498.464   3-dp rate 132 491.520
    871 x 20.091800000  full precision  17 499.958   3-dp rate  17 500.132
```

The migrator was quantizing **each factor** to Nexora's 3 decimal places and
*then* multiplying. KGeCom stores rates as `decimal(18,9)` and multiplies at
full precision. Fixed centrally in `base/quantities.product()`, which multiplies
at source precision and quantizes once.

`unit_price` still stores 3 dp — the column holds no more — so those 15 lines
show a total that is not exactly their own displayed quantity times their own
displayed price. That is the deliberate trade: the rate cannot be represented,
the money can, and the money is what gets reconciled. Each of the 15 is warned
in the run report.

**The same defect was present in waves 7 and 8**, where it had gone unnoticed
because every money check compared Nexora against the source *rounded the same
wrong way*. Wave 8's plan had even recorded the resulting 168.18 gap and
explained it away as unavoidable. Corrected there too:

| Wave | Rows corrected | Worst single line |
|---|---|---|
| 7 — `BOQHeaderLineItem.estimated_cost` | 110 | 47.60 |
| 7 — `BOQBudgetingLine.planned_cost` | 19 | 36.80 |
| 8 — `RequisitionLineItem.line_total` | 174 | **175.00** |
| 10 — `PurchaseOrderLineItems.line_total` | 15 | 6.94 |

Waves 1–6 are unaffected: they copy amounts from the source rather than deriving
them, and no other multiplication remains anywhere in the migrators.

### Bugs found and fixed

**Rounding order (waves 7, 8, 10).** Above. `base/quantities.product()`.

**Wave 7's budget migrator discarded line-only changes.** Its `diff()` compared
header fields only and `sync_lines()` ran solely from `apply_update()`, so the
first corrective `--refresh` reported *0 budget lines updated* when 19 were
wrong. The identical defect wave 8 had already found and fixed; the budget
migrator now carries the same `LINES_CHANGED` sentinel and resolves each line
exactly once onto `payload['_resolved']` so warnings are not filed twice.

**Wave 8 reset fulfilment status on every line edit.** `_apply_derived` set
`order_status`, `receive_status`, `issue_status` and `transfer_status` back to
their unfulfilled values whenever a line changed, and recomputed `line_total`
from the stored 3-dp values — which would have undone the precision fix on the
next run. Wave 10 owns `order_status` and wave 11 owns the rest, so a later
price correction would have silently un-ordered a line that has a purchase order
against it. Those four are now set on creation only, and `line_total` is never
re-derived.

**The write-back wrote values Nexora forbids, and then hid it.** KGeCom allows
over-ordering a requisition line; Nexora's `RequisitionLineItem.clean()` does
not. The write-back used a queryset `update()`, which skips validation entirely,
so 68 invalid rows went in silently. The violation only surfaced when wave 8's
next `--refresh` tried to re-save those requisitions and **all 45 failed
`full_clean`** — the migration's own re-run being the thing that caught it.
Decision 11 caps them; each cap is recorded.

**The write-back accumulated nothing on a re-run.** It gathered its figures in
`sync_lines`, which only executes for a row that was created or changed. On a
`--refresh` over already-correct orders it therefore saw almost nothing, and the
capping fix appeared to work while silently capping zero lines. Moved into
`project_lines`, which `build_payload` always calls, so the write-back has the
complete picture on every run regardless of what changed.

**A UUID compared against its own string matched nothing.** The first capping
attempt keyed `requisition_quantity` by `pk` (a `UUID`) and looked it up by the
string form held in the accumulator. Every lookup returned `None`, every line
looked within its limit, and the run reported success having capped nothing.
Both sides are now `str()`.

**Wave 8 was resetting the flag wave 10 sets.** `raised_for_purchase_order` is
seeded `False` by wave 8 because no purchase order exists when a requisition is
created — but it was not in that migrator's `update_exclude`, so the corrective
`--refresh` set all 267 raised requisitions back to `False`. Both it and
`purchase_order_no` are now excluded from updates there: seeded at creation,
owned by wave 10 thereafter.

**`RequisitionRaisedForPO.raise_no` could not be generated by the model.** Its
generator calls `timezone.now()` and takes its serial from the most recently
created row, so it hands out a different number on every run and leaves
`locate()` nothing stable to match — the same shape of defect waves 3, 7 and 8
each needed an eager numbering pass for. The migrator derives it from source
facts only: `{project}-RAISE-{YYMMDD}-{old requisition id}`.

---

## 6. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled both source tables, all 5 referencing tables and the live PO list; asked and answered the ten open questions | Plan written |
| 2026-08-25 | Built the raise migrator, the header+lines migrator and the wave orchestrator; registered `purchase_order` | Dry run 271 raises / 365 orders / 720 lines, 0 failed |
| 2026-08-25 | Live run | 271 + 365 + 720, 2 orders and 50 lines skipped, 0 failed, 46.8 s |
| 2026-08-25 | Full target audit | Money, mappings, numbering, write-back and wave 11 readiness all clean |
| 2026-08-25 | Cross-checked 19 orders against the live KGeCom screen | **18/19** — exposed the rounding-order defect |
| 2026-08-25 | Fixed `base/quantities.product()`; corrected waves 7, 8 and 10 | See the table above |
| 2026-08-25 | Wave 8 `--refresh` after the precision fix | **45 requisitions failed** — exposed that the write-back had written 68 over-ordered quantities past Nexora's validation |
| 2026-08-25 | Decision 11: cap at the requested quantity | Fixed the write-back's accumulation point and its UUID key lookup; 68 lines capped and flagged |
| 2026-08-25 | Stopped wave 8 clobbering `raised_for_purchase_order`; re-ran waves 8 and 10 | 0 failed; 267 requisitions raised, 633 lines with an ordered quantity, 0 violating any invariant |
| 2026-08-25 | Re-checked the corrected documents against the live screen | `PO-260311-142` 149,998.42 → 149,998.422; requisition line 52331 200,025.00 → 200,025.000 — **match** |
| 2026-08-25 | Idempotency check across waves 7, 8 and 10 | 0 created / 0 updated on all three (8.8 s / 43.8 s / 2.1 s) |
