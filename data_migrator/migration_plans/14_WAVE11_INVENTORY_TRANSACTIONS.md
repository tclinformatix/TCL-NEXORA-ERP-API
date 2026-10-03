# Wave 11 — Inventory transactions

Status: **DONE** (2026-08-25)
Module: `inventory_transactions` · Depends on: `purchase_order` (wave 10), and through it waves 3, 7, 8

Four source pairs were scoped to this wave. Two of them turn out to hold real
operational history and two hold abandoned tests:

| Source | Rows | Target | Verdict |
|---|---|---|---|
| `Erp.MaterialReceive` (+`Detail`) | 2 607 / 2 826 | `GoodsReceiptNote` (+ line items) | **migrate** |
| `Erp.IssueMasterInfo` (+`IssueDetailInfo`) | 48 / 96 | `MaterialIssue` (+ line items, + sources) | **migrate** |
| `Erp.StockAdjust` (+`Detail`) | 2 / 4 | `StockAdjustment` | **skip — test data** |
| `Erp.OrderDeliver` (+`Detail`) | 3 / 1 | Delivery challan | **skip — test data** |

This is the wave that rebuilds the stock ledger. **It must not post to the
general ledger** — wave 6 already migrated all 7 560 vouchers, including every
purchase and inventory entry, and posting again would double the book.

---

## 1. Source profile (CompanyId = 2, measured 2026-08-25)

### Goods receipts — `Erp.MaterialReceive`

| Fact | Value |
|---|---|
| Headers | 2 607 — **2 570 active**, 2 510 submitted |
| `ReceiveNo` | 2 607 rows, **2 607 distinct**, 0 blank, max length 9 (`MR-002607`) |
| `PurchaseOrderId` | **populated and resolvable on all 2 607** — there is no PO-less receipt in this data |
| GRN vendor vs its PO's supplier | **2 607 agree, 0 differ** |
| `StockInfoId` | 3 distinct warehouses (3, 36, 2), all migrated in wave 2 |
| `ReceivedBy` | 32 distinct; **4 do not resolve** to `dbo.Employee` |
| `ReceivedDate` range | 2024-12-09 → **2026-12-29** — 1 row in 2024, 444 in 2025, 2 162 in 2026 |
| ...of which dated in the future | **20** (2026-10-01 → 2026-12-29) |
| `ChallanNo` / `ChallanDate` | populated on **all 2 607** |
| `TotalAmount` | **0.00 on every row** — computed by the screen, never written back (the wave 7 `Amount` pattern exactly) |
| Charges | only `TruckFare`, on 84 rows. `LabourBill`, `CandFBill`, `WareHouseRentBill`, `FinancialCharge`, `ValueAdjustment`, `TDSDiduction`, `Discount` are **0 on every row** |
| Dead columns | `MaterialReceiveStatus` is `''` on all 2 607; `MaterialType` is `'R'` on all; `UnloadingDate`, `TruckNo`, `DriverName`, `Remarks`, `AllowLabourBill` never populated |

### Goods receipt lines — `Erp.MaterialReceiveDetail`

| Fact | Value |
|---|---|
| Rows | 2 826 — 2 799 active, **22 flagged `IsReturn = 1`** |
| Headers with no line at all | 20 · with no *active* line | 44 |
| `ProductId` unresolved | **0** — all 119 distinct products migrated in wave 3 |
| `PurchaseOrderDetailFk` | **all 2 826 resolve**; 468 distinct PO lines, every one migrated by wave 10 |
| `ReceiveQty <= 0` | 7 · `UnitPrice <= 0` | 0 |
| `StockInQty` differs from `ReceiveQty` | 2 · `StockInRate` differs from `UnitPrice` | 91 |
| `Deduction`, `VATAddition`, `ProductDiscount`, `BagQty` | **0 on every row** |
| Σ `ReceiveQty × UnitPrice` | 492 760 948.613 (active non-return lines on active headers: **480 340 917.766**) |
| PO lines received **over** the ordered quantity | 28 |

### Material issues — `Erp.IssueMasterInfo` / `IssueDetailInfo`

| Fact | Value |
|---|---|
| Headers | 48 — 44 active, 43 acknowledged, 48 distinct `IssueNo` |
| `IssueDate` range | 2025-11-30 → 2026-06-23 |
| `FromDepartmentId` / `ToDepartmentId` | **both are `Erp.StockInfo` ids, not departments** — every row is 3 (TCL Central Store). The wave 5 and wave 8 misnaming trap for the third time |
| `RequisitionId` | populated and resolvable on all 48; 30 distinct requisitions |
| Lines | 96 — 93 active, 0 with `RMQ <= 0`, 0 with `CostingPrice <= 0` |
| `RequisitionItemDetailId` | a **`uniqueidentifier`** — it joins `Erp.RequisitionItemDetail.RequistionItemDetailId` (the GUID), *not* `ReqItemDetailId`. All 96 resolve |
| Σ `RMQ × CostingPrice` | 116 256 043.750 (active: 116 165 693.494) |

### Stock adjustments — `Erp.StockAdjust`

Two records, and both are tests:

```
6784  SA-RM00001  2024-10-02  StockInfoId=0  remarks=''      created by 'KG ISS Test'
6787  SA-RM00002  2024-11-10  StockInfoId=0  remarks='test'  created by 'Tanvir Ahmed'
```

`StockInfoId = 0` on both — **no warehouse**, which `StockAdjustment.warehouse`
requires. Of their four detail lines, **products 23887 and 23885 do not exist**
in `Erp.Product` (the wave 9 phantom-product pattern), and the other two belong
to the record whose own remarks say `test`. Both dates precede the first real
goods receipt (2024-12-09).

### Delivery challans — `Erp.OrderDeliver`

Three headers, **one** detail line between them, and that line has
`ProductId = 0` — which does not exist — with `Amount = 0.00`. All three were
created on the same day (2025-12-14) by one user, numbered `DC14122500001`–`3`.
`Erp.OrderDeliver` is KGeCom's *finished-goods sales* delivery module
(`ProductType = 'F'`, `OrderMasterId` pointing at a BOQ division); TCL is a
construction contractor and does not sell finished goods.

---

## 2. Decisions

| # | Question | Decision |
|---|---|---|
| 1 | The general ledger | **Suppress every journal posting.** Wave 6 owns the GL and already carries these transactions; posting again would double the book. `GoodsReceiptNote.journal_entry` and `MaterialIssue.journal_entry` are left null. |
| 2 | `PurchasePayableRecord` | **Not created.** It is built from the GRN's journal entry, which decision 1 removes, and wave 6 already migrated the payable side of every purchase voucher. |
| 3 | Which stock bucket do receipts land in? | **`AVAILABLE`, as `PURCHASE_RECEIPT`.** Posted through the same `StockMovementService` the application uses, so the ledger, weighted-average balances and cost layers are built identically — but with the bucket that matches what happened. KGeCom has no QC step; routing 480m of stock into QUARANTINE would make every migrated item unissuable on day one, and auto-releasing it would fabricate 2 570 inspections with invented inspectors and dates. |
| 4 | The 20 future-dated receipts | **Migrate as-is with the real date, each flagged.** `GRNCreationService.parse_receive_date` refuses a future date, but that guard exists to stop a user fat-fingering a *new* receipt — it is not a claim about history that already exists. The migrator writes the model directly, so the receipt keeps the date KGeCom shows and every cross-check still matches. |
| 5 | The 22 `IsReturn` lines (761 510) | **Migrate the line, book no stock, flag each.** The GRN then shows the same lines KGeCom shows, but a return is not a receipt and contributes nothing to the ledger. Booking a negative movement instead would need a return date, document and destination the source does not record. |
| 6 | Stock adjustments (2) | **Skip.** See §1 — no warehouse, phantom products, `test` in the remarks. Wave 14 posts the *real* stock reconciliation from the live RM Stock Report; that is where genuine adjustment belongs. |
| 7 | Delivery challans (3) | **Skip.** One line, referencing product 0, worth nothing, in a finished-goods sales module a construction contractor does not use. |
| 8 | The 44 receipts with no usable line | **Migrate the header anyway**, as waves 8 and 10 did. An empty receipt is visible and harmless; a missing one is not, and 20 of them have no line in KGeCom either. |
| 9 | Receipts exceeding the ordered quantity (28 PO lines) | **Record what was received.** `PurchaseOrderLineItems.received_quantity` has no ceiling in Nexora — unlike `RequisitionLineItem.ordered_quantity`, which wave 10 had to cap. Over-delivery is ordinary in construction and the model permits it. |
| 10 | `TotalAmount = 0` on every header | **Recompute from the lines**, as wave 7 did for BOQ costs. The old screen computes the figure at render time and never writes it back; recomputing is the faithful reading. |

---

## 3. Field mapping

### `GoodsReceiptNote`

| Target | Source | Notes |
|---|---|---|
| `grn_no` | `ReceiveNo` | 2 607 distinct; de-dup suffix built anyway, as every prior wave has needed one |
| `source_type` | `'PURCHASE_ORDER'` | every receipt has a PO |
| `purchase_order` | `PurchaseOrderId` → wave 10 | |
| `challan_no`, `receive_date` | `ChallanNo`, `ReceivedDate` | both populated on all rows |
| `received_by` | `ReceivedBy` → `dbo.Employee.Id` → snapshot | 4 unresolvable fall back to the created-by actor |
| `created_by` | `CreatedBy` (a `TCL…` code) | |
| `warehouse` | `StockInfoId` → wave 2 | |
| `status` | `IsActive`/`IsSubmitted` → `APPROVED` / `DRAFT` | the source's own `MaterialReceiveStatus` is empty on every row |
| `total_transport_cost` | `TruckFare` | the only charge in use (84 rows) |
| `total_load_unload_cost` | `LabourBill` | zero throughout, carried for completeness |
| `grn_value_base` | Σ line `received_quantity × received_unit_cost` | decision 10 |
| `journal_entry`, `purchase_payable` | — | null, decisions 1 and 2 |
| `inspected_*` | — | null; KGeCom records no inspection |
| `created_at` | `ReceivedDate` | back-dated after insert (`auto_now_add`) |

### `GoodsReceiptNoteLineItem`

| Target | Source | Notes |
|---|---|---|
| `line_no` | sequential by `MaterialReceiveDetailId` | |
| `po_line_item` | `PurchaseOrderDetailFk` → wave 10 | all 2 826 resolve |
| `item` | `ProductId` → wave 3 | 0 unresolved |
| `received_quantity` | `ReceiveQty` | |
| `received_unit_cost` | `StockInRate` ?? `UnitPrice` | `StockInRate` is the rate the old system actually stocked at; it differs on 91 lines |
| `accepted_quantity` | = `received_quantity` for a normal line, **0 for a return** | decision 5 |
| `rejected_quantity` | 0 | KGeCom records no rejection |
| `transport_cost`, `load_unload_cost` | allocated by value from the header | only the 84 `TruckFare` rows carry anything |

### `MaterialIssue` / `MaterialIssueLineItem`

| Target | Source | Notes |
|---|---|---|
| `issue_no` | `IssueNo` | 48 distinct |
| `warehouse` | `FromDepartmentId` → wave 2 | it is a `StockInfo` id, not a department |
| `requisition` | `RequisitionId` → wave 8 | all 48 resolve |
| `project`, `cost_center` | from the requisition | |
| `issue_date`, `issued_by` | `IssueDate`, `IssuedBy` | |
| `status` | `Achknolagement`/`IsActive` → `APPROVED` / `DRAFT` | |
| `item` | `RProductId` → wave 3 | |
| `requisition_line` | `RequisitionItemDetailId` (**GUID**) → `RequistionItemDetailId` → wave 8 | all 96 resolve |
| `quantity`, `unit_cost` | `RMQ`, `CostingPrice` | |
| `total_cost` | `product(RMQ, CostingPrice)` | full source precision, quantized once — see waves 7/8/10 |
| `source_link_basis` | `'UNTRACEABLE'` — KGeCom records no receipt behind an issue and the stock is commingled weighted-average, so provenance is genuinely unknowable. No `MaterialIssueLineSource` rows are written, which is what the model itself prescribes for that case | |
| `journal_entry` | — | null, decision 1 |

### Stock ledger

Each accepted receipt line becomes one `StockMovementService.apply_in`
(`PURCHASE_RECEIPT` → `AVAILABLE`); each issue line one `apply_out`. Replay is
**strictly chronological** by `ReceivedDate` then `IssueDate`, so the
weighted-average cost each movement sees is the one it would have seen live.

---

## 4. Where Nexora cannot take what KGeCom has

| # | Gap | Countermeasure |
|---|---|---|
| 1 | `GRNCreationService.parse_receive_date` refuses a future date; 20 real receipts carry one. | The migrator writes the model directly and flags each. The guard is for data entry, not for history. |
| 2 | Nexora's receive path is QC-gated; KGeCom has no QC. | Post `PURCHASE_RECEIPT` into `AVAILABLE` through the same movement service, so the ledger is built exactly as the app builds it, without asserting an inspection that never happened. |
| 3 | A GRN line is a receipt; KGeCom overloads it with returns via `IsReturn`. | The line is migrated with `accepted_quantity = 0` so it appears on the document but moves no stock, and each is recorded. |
| 4 | `GoodsReceiptNote.journal_entry` and `PurchasePayableRecord` are how a native GRN reaches the GL. | Both left null — wave 6 owns the GL. Recorded here so a later reader does not read the nulls as a defect. |
| 5 | `StockAdjustment.warehouse` is NOT NULL; both source adjustments have `StockInfoId = 0`. | Moot — the records are test data and are skipped (decision 6). |

---

## 5. Results

| | Source | Migrated | Skipped | Failed |
|---|---|---|---|---|
| `GoodsReceiptNote` | 2 607 | **2 607** | 0 | 0 |
| `GoodsReceiptNoteLineItem` | 2 826 | **2 799** | 27 | 0 |
| `MaterialIssue` | 48 | **48** | 0 | 0 |
| `MaterialIssueLineItem` | 96 | **93** | 3 | 0 |
| `InventoryStockLedger` | — | **2 844** (2 753 in, 91 out) | 2 short | 0 |
| `WarehouseStockBalance` | — | **110 buckets** | — | — |

First run 230 s; plain re-run **8.3 s / 0 created / 0 updated / 0 new movements**.

### Verification against source

| Check | Result |
|---|---|
| Receipts | 2 607 of 2 607, all `grn_no` distinct |
| Status split | **2 510 APPROVED / 97 DRAFT** — matches the source's `IsSubmitted` exactly |
| Issue status | **43 APPROVED / 5 DRAFT** — matches `Achknolagement` exactly |
| `challan_no` distinct | **2 607** — the unique constraint holds; 466 suffixed, 2 141 kept verbatim |
| Receipts with no PO, or with both a PO and a requisition | **0 / 0** |
| APPROVED receipts with no approver | **0**; APPROVED issues with no approver | **0** |
| Receipts or issues carrying a **journal entry** | **0 / 0** — wave 6 keeps the GL |
| Receipts carrying a payable | **0** |
| Receipt lines with no PO line | **0**; with `accepted > received` | **0** |
| Issue lines tagged to a requisition line | **93 of 93** |
| `grn_value_base` vs the source at full precision | 487 062 427.753 vs 487 062 427.753 — **0.000 apart** |
| Issue `total_cost` vs source | 116 165 693.496 vs 116 165 693.496 — **0.000 apart**; header value equals the line sum |
| Ledger rows carrying a journal entry | **0** |
| Ledger rows in QUARANTINE | **0** — decision 3 |
| Every bucket's balance rebuilt from its own ledger rows | **0 disagreements** across 110 buckets |
| Negative balances | **0** |
| Mappings vs live rows | 2 607 / 2 799 / 48 / 93, **0 orphans, 0 unmapped** |
| `receive_date` range | 2024-12-09 → 2026-12-29, back-dated onto `created_at` |
| Re-run | 0 created, 0 updated, 0 new movements, same 2 shortfalls |

### Skips and warnings

| Count | Reason |
|---|---|
| 466 | challan number repeats in KGeCom; suffixed for the unique constraint |
| 37 | source receipt soft-deleted; no equivalent state in Nexora |
| 27 | receipt line soft-deleted in KGeCom |
| 24 | receipt line has zero or negative quantity; migrated, books no stock |
| 22 | **supplier return** — migrated, books no stock (decision 5) |
| 20 | **receipt dated in the future** — migrated as-is (decision 4) |
| 4 | source issue soft-deleted |
| 3 | issue line soft-deleted in KGeCom |
| 2 | **insufficient stock on hand at the issue date** — issue migrated, movement withheld |

### Write-back onto waves 8 and 10

Wave 8 left every requisition line `NOT_RECEIVED` / `NOT_ISSUED` and wave 10 left
every purchase-order line at `received_quantity = 0`, because when those
documents were migrated no receipt existed. Wave 11 closes the chain:

| | Result |
|---|---|
| PO lines given a received quantity | **443** |
| Purchase orders advanced | **192** — 133 `FULLY_RECEIVED`, 59 `PARTIALLY_RECEIVED` |
| Requisition lines given a received quantity | **420** — 341 FULLY, 79 PARTIALLY |
| Requisition lines given an issued quantity | **73** — 68 FULLY, 5 PARTIALLY |
| Received quantities capped by `clean()` | 45, each recorded with the real figure |
| Issued beyond what was requested | 6, **recorded as-is** — that axis has no ceiling in Nexora |
| `received > ordered` (budgeted) / `received > requested` (general) | **0 / 0** |
| `received > 0` but `NOT_RECEIVED` | **0** |

**Nexora already has a helper for exactly this** —
`requisition_management.utils.fulfilment_sync.recompute_for_lines`, source-based
and idempotent by design. It is deliberately not used, because it would quietly
undo two earlier waves:

* It writes through `RequisitionLineItem.save()`, which recomputes `line_total`
  as `quantity x unit_price` from the stored 3-decimal columns — reversing the
  full-precision correction waves 7, 8 and 10 needed. Touching 636 lines would
  have silently re-broken 174 of them.
* Its `_sum_ordered_quantity` sums PO line quantities with no ceiling, so it
  would restore the 68 over-ordered values wave 10 capped — the ones the model's
  own `clean()` rejects.

The write-back therefore does its own recompute in wave 10's shape: aggregate
totals, cap what the model caps, write with `update()`, derive each status
set-based. After it ran, `Sum(line_total)` on the requisition lines still reads
2 130 871 127.525 — the precision fix intact.

### Cross-application check

Two whole months were read off KGeCom's live `Material Receive List` and compared
as **sets**, not samples — every receipt in the window, with its status:

| | Live rows | Created after the restore | Inside the window | In Nexora | Missing | Status mismatch |
|---|---|---|---|---|---|---|
| March 2026 | 176 | 79 | 97 | **97** | **0** | **0** |
| April 2026 | 213 | 127 | 86 | **86** | **0** | 1 |

The single mismatch, `MR-002525`, is **not a migrator defect**. The restore has
it `IsSubmitted = False` with no `ModifiedDate` at all; the live system shows it
Submitted. Someone submitted it after the snapshot — the restore's newest
`ModifiedDate` is 2026-07-30 and its newest `CreatedDate` 2026-08-01. Checking
the restore date before treating a live-vs-Nexora gap as a bug is exactly what
`99_RUNBOOK.md` §4 asks for, and this is the case it was written about.

**Against the restore, 184 of 184 agree.** Fourteen receipts were additionally
opened individually in KGeCom: receipt number, challan number and line count
matched on all fourteen.

### Bugs found and fixed

**The dry run reported zero stock movements.** The replay reads the database,
and a dry run has written nothing — so it said nothing about the one risk worth
knowing before committing: whether the issues can be posted at all. This is the
same defect waves 6, 7 and 8 each shipped, in a new place. Both document
migrators now collect the movements they *would* make, and the replay simulates
the chronological pass over them, reporting the real counts and naming every
line that would be refused.

**A refused withdrawal was retried on the next run, and succeeded.** The first
design asked `apply_out` and treated its refusal as the answer. That makes the
outcome depend on database state: on a re-run every movement already exists, so
the balance reflects the *whole* history including receipts dated after the
issue, and two withdrawals the chronological pass had correctly refused went
through — booked against stock that had not yet arrived. The same command
produced different books on the second run. Shortfalls are now decided by
projecting the chronological sequence **before** anything is posted, so the
answer is a property of the source data and identical on every run. The module
was reset and replayed to clear the two wrongly-posted movements.

**The dry-run projection was pessimistic.** It deducted the quantity even when
it had just declared the line short, starving a later line that in reality had
stock — predicting 3 shortfalls where the live run found 2. `apply_out` raises
before touching the balance, so the projection now does the same.

---

## 6. Execution log

| Date | Action | Result |
|---|---|---|
| 2026-08-25 | Profiled all four source pairs and their referencing tables; read the GRN creation, approval, stock-posting and movement services; checked the live RM Adjustment and Delivery Challan lists; asked and answered the open questions | Plan written |
| 2026-08-25 | Built the GRN migrator, the issue migrator, the chronological stock replay and the wave orchestrator; registered `inventory_transactions` | Dry run 2 607 / 2 799 / 48 / 93, 0 failed |
| 2026-08-25 | Dry run reported 0 stock movements | Both migrators now project their movements; the dry run simulates the ledger and names the shortfalls |
| 2026-08-25 | Live run | 2 607 receipts + 48 issues + 2 844 ledger rows, 0 failed, 226 s |
| 2026-08-25 | Re-run for idempotency | **Posted 2 extra movements** — exposed the retry-against-current-balance defect |
| 2026-08-25 | Fixed the replay to project shortfalls first; `reset_module` + full re-run | 2 753 in / 91 out / 2 short, 0 failed, 230 s |
| 2026-08-25 | Idempotency re-run | 0 created / 0 updated / 0 new movements / same 2 shortfalls, 8.3 s |
| 2026-08-25 | Full target audit | Money exact, 110 balance buckets all agree with their own ledger rows, 0 orphans |
| 2026-08-25 | Cross-checked March and April 2026 as complete sets against the live screen | **184/184 against the restore**; the one live divergence is a post-snapshot edit |
| 2026-08-25 | Found the wave had never written back onto waves 8 and 10 | Built `fulfilment_writeback`; 443 PO lines, 192 orders advanced, 420 + 73 requisition lines, 45 capped, 6 over-issues recorded |
| 2026-08-25 | Re-ran to confirm the write-back is idempotent | 0 created / 0 updated / 0 new movements / 0 statuses advanced; `line_total` unchanged at 2 130 871 127.525 |

---

## Amendment 2026-10-01 — `created_at` is KGeCom's `CreatedDate`

`created_at` used to be back-dated to `ReceivedDate` (`IssueDate` for issues).
12 receipts carry Oct–Dec 2026 receive dates in KGeCom, so their creation
timestamps were in the future. **Decision (user):** `created_at` = KGeCom
`CreatedDate` for every receipt and issue; `receive_date` / `issue_date` stay as
KGeCom shows them. Both migrators collect it in `fetch_source` and write it via
the base `backdate()`, so an unchanged-hash re-run repairs old rows too.

| Date | Run | Result |
|---|---|---|
| 2026-10-01 | Merge into `TCL-ERP-PROD` | 83 GRN + 1 issue created; `created_at` written on all 3,429 GRNs + 62 issues; 0 in the future |
