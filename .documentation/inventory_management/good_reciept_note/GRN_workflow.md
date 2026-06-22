# Goods Receipt Note (GRN) — Full Feature Plan
## Touches: `inventory_management` · `procurement` · `accounting`

> **Last reviewed:** 2026-06-21 · branch `farhan_project_management`

---

## ⚠️ CURRENT FLOW UPDATE — Receive-to-Quarantine (supersedes inline inspection)

The GRN now follows a **receive-to-quarantine** model to integrate with the
[QC Inspection module](../quality_control/qc_and_debit_note_workflow.md). The sections below
marked **“(LEGACY)”** describe the original inline-inspection design and are kept for history —
**they no longer reflect runtime behaviour.**

**What changed:**
- **State machine is now:** `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`; `APPROVED → REVERSED`).
  The `submit-inspection` / `inspect` endpoints have been **removed** (the routes now 404, and the
  `submit_for_inspection` / `mark_inspected` service methods were deleted). The
  `PENDING_INSPECTION` / `INSPECTED` enum values are retained only for historical rows and are no
  longer reachable. Accept/reject moved to QC.
- **`submit-approval` now starts from `DRAFT`** (not `INSPECTED`).
- **Approval cascade books the FULL `received_quantity` into the `QUARANTINE` stock bucket**
  (`movement_type = QC_RECEIPT_QUARANTINE`), not just an accepted quantity. The journal
  (`Dr Inventory / Cr AP`), PO `received_quantity` update, and `PurchasePayableRecord` are all on
  the **received-quantity** basis.
- **Reversal** reverses the `QUARANTINE` bucket and is **blocked once QC has dispositioned** the goods.
- Accept/reject of quantities now lives on the **QC Inspection** document (see the QC doc).

**Current state machine:**
```
DRAFT ──(submit-approval)──► PENDING_APPROVAL ──(signatory approve → cascade)──► APPROVED
   │                                  └──(signatory / manual reject)──► REJECTED
   └──(reject)──► REJECTED
APPROVED ──(reverse, if no QC yet)──► is_reversed=True (status stays APPROVED)
```

Everything else (atomic cascade ordering, weighted-average valuation, journal structure,
partial-delivery guards) is unchanged in spirit — only the **quantity basis (received, into
quarantine)** and the **removal of the inline inspection step** differ. For the post-receipt
accept/reject/return/scrap accounting, see the
[QC + Debit Note workflow](../quality_control/qc_and_debit_note_workflow.md).

---

## Context

The GRN is the handoff point where procured goods physically enter the warehouse. When a GRN is approved it must simultaneously:
- move stock into the warehouse (inventory effect)
- post a GL journal (Dr Inventory / Cr AP — accounting effect)
- update PO fulfillment counters (procurement effect)
- create a hidden purchase payable record for downstream payment tracking

Everything is reversible (records are kept, reversal entries are created). Partial delivery across multiple GRNs per PO must be tracked and guarded at every layer.

---
## File Structure

Follow exact modular pattern from `requisition_management/` and `manage_inventory/`:

```
inventory_management/
└── manage_material_recieve/
    ├── models.py                        ← extend existing
    ├── migrations/                      ← new migration for added fields
    ├── serializers/
    │   ├── __init__.py
    │   ├── grn_serializers.py           ← List, Detail, Create, Update serializers
    │   └── grn_line_serializers.py      ← Line CRUD serializers
    ├── views/
    │   ├── __init__.py
    │   └── grn_views.py                 ← GRNViewSet with @action lifecycle methods
    ├── utils/
    │   ├── __init__.py
    │   ├── grn_utils.py                 ← CRUD: create, update, list, detail, delete
    │   ├── grn_stock_posting_service.py ← stock ledger + balance update
    │   ├── grn_journal_posting_service.py ← auto journal creation
    │   └── grn_approval_service.py      ← orchestrator (atomic flow)
    └── urls.py

inventory_management/
└── stock_management/
    ├── __init__.py
    ├── models.py
    ├── migrations/
    ├── serializers.py                   ← StockLedger + Balance read serializers
    ├── views.py                         ← read-only ViewSets
    ├── utils.py                         ← stock query helpers
    └── urls.py

procurement/
└── purchase_payable/
    ├── __init__.py
    ├── models.py
    ├── migrations/
    ├── serializers/
    │   ├── __init__.py
    │   └── payable_serializers.py
    ├── views/
    │   ├── __init__.py
    │   └── payable_views.py             ← read-only + config setup ViewSets
    ├── utils/
    │   ├── __init__.py
    │   └── payable_utils.py
    └── urls.py
```

## GRN Lifecycle & State Machine  (LEGACY — see "Current Flow Update" above)

```
DRAFT
  → [submit_for_inspection]  → PENDING_INSPECTION
  → [cancel]                 → REJECTED (with reason)

PENDING_INSPECTION
  → [mark_inspected]         → INSPECTED  (sets inspected_by, accepted/rejected qty per line)
  → [reject]                 → REJECTED

INSPECTED
  → [approve]                → PENDING_APPROVAL  ← enters signatory workflow (ERPSignatoryApproval layers)
  → [reject]                 → REJECTED

PENDING_APPROVAL
  → [signatory approved]     → APPROVED   ← triggers full downstream cascade (atomic)
  → [signatory rejected]     → REJECTED

APPROVED
  → [reverse]                → APPROVED (original stays APPROVED, new reversal GRN created as REVERSED)

REJECTED  — terminal, no further transitions
REVERSED  — terminal (reversal GRN document)
```

---

## GRN Approval Cascade (Atomic — all or nothing)

> **(PARTIALLY LEGACY)** The cascade ordering and atomicity still hold, but the **quantity
> basis is now `received_quantity` posted into the `QUARANTINE` bucket** (movement
> `QC_RECEIPT_QUARANTINE`), not `accepted_quantity` into available stock. Pre-check #1
> ("status must be INSPECTED") is now "status must be DRAFT (via submit-approval)". See the
> Current Flow Update at the top.

Called from `GRNApprovalService.approve(grn, approver)` inside `@transaction.atomic`:

```
Pre-checks (ValidationError if any fail):
  1. GRN status must be INSPECTED
  2. PO status must be in [APPROVED, SENT_TO_VENDOR, PARTIALLY_RECEIVED]
  3. PO must not be CANCELLED, CLOSED, FULLY_RECEIVED (already complete)
  4. At least one GRN line has accepted_quantity > 0
  5. For each line: existing received_qty + this accepted_qty ≤ po_line.ordered_quantity
  6. ItemCategory.inventory_account must be set for every item's category
  7. ProcurementAccountingConfig for company must exist with default_ap_account set

Execution:
  A. GRNStockPostingService.post_receipt(grn)
     - For each GRN line (accepted_quantity > 0):
       - Calculate unit_cost = po_line.unit_price (base currency converted)
       - Compute weighted average (WarehouseStockBalance.average_unit_cost logic)
       - Create InventoryStockLedger entry (PURCHASE_RECEIPT)
       - Upsert WarehouseStockBalance (quantity += accepted_qty, recalc avg cost)

  B. GRNJournalPostingService.post_grn_journal(grn)
     - Group GRN lines by ItemCategory
     - Build lines_data:
         Dr lines: one per category → ItemCategory.inventory_account, amount = accepted_qty × unit_cost + allocated_landed_cost
         Cr line: ProcurementAccountingConfig.default_ap_account, amount = sum of all Dr, subsidiary_entity = Supplier
     - Call _build_and_post_entry() [same pattern as asset event_utils.py:61]
     - Returns JournalEntry (status=SUBMITTED → POSTED via PostingEngine)
     - Link journal_entry back to InventoryStockLedger entries

  C. PO fulfillment update:
     - For each GRN line: po_line.received_quantity += accepted_quantity, save()
     - Recompute PO status: PARTIALLY_RECEIVED or FULLY_RECEIVED
       (FULLY_RECEIVED when all lines: received_qty == ordered_qty)

  D. PurchasePayableRecord creation:
     - Create PurchasePayableRecord linking grn, po, requisition, supplier
     - Create PurchasePayableLineItem for each accepted line
     - is_system_created = True
     - ap_journal_entry = journal entry from step B
     - status = OUTSTANDING

  E. Update GRN:
     - grn.status = APPROVED
     - grn.approved_by = approver, grn.approved_at = now()
     - grn.journal_entry = journal entry from step B
     - grn.payable_record = payable record from step D
     - grn.grn_value_base = total inventory value posted
     - grn.save()
```

---

## GRN Reversal Flow (Atomic)

Called from `GRNApprovalService.reverse(grn, reversed_by, reason)`:

```
Pre-checks:
  1. GRN status must be APPROVED
  2. GRN must not already be reversed (is_reversed=False)
  3. For each line: warehouse stock must have enough quantity to deduct
     (WarehouseStockBalance.quantity >= accepted_quantity for item+warehouse)
  4. PO must not be CLOSED or FULLY_BILLED

Execution:
  A. Create mirror GRNStockLedger entries (REVERSAL_RECEIPT, is_reversal=True, reversal_of=original)
     - quantity_out = original accepted_qty, quantity_in = 0
     - Deduct from WarehouseStockBalance
     - Recalculate average cost

  B. Reverse journal entry:
     - Call PostingEngine.reverse_entry(original_journal_entry, date=today, reason=reason)
     - This creates a new POSTED reversal entry with swapped DR/CR
     - Original entry status → REVERSED

  C. Revert PO fulfillment:
     - For each line: po_line.received_quantity -= accepted_quantity
     - Recompute PO status (back to PARTIALLY_RECEIVED or APPROVED)

  D. Update PurchasePayableRecord:
     - payable_record.status = REVERSED
     - payable_record.save()

  E. Update original GRN:
     - grn.is_reversed = True
     - grn.save() (status stays APPROVED — record preserved as history)
```

---

## Validations (Comprehensive)

**GRN Create:**
- PO must exist and belong to same company
- PO status must be in [APPROVED, SENT_TO_VENDOR, PARTIALLY_RECEIVED]
- Cannot create duplicate GRN for same PO with same challan_no (warn, not block)
- Warehouse must belong to same company

**GRN Line Add/Update:**
- `po_line_item.purchase_order` must match `grn.purchase_order`
- No duplicate GRN lines for the same `po_line_item` within one GRN
- `received_quantity` > 0
- `received_quantity` ≤ `po_line.ordered_quantity - po_line.received_quantity` (across all existing approved GRNs)
- Cannot modify lines after GRN is PENDING_INSPECTION or beyond

**Mark Inspected:**
- `accepted_quantity + rejected_quantity ≤ received_quantity` per line
- If `rejected_quantity > 0`, `rejection_reason` required
- `inspected_by` required

**Submit for Signatory Approval (INSPECTED → PENDING_APPROVAL):**
- GRN must be INSPECTED
- At least one line with accepted_quantity > 0
- Creates ERPSignatoryApproval records (same engine as PO)
- Notifies first approval layer

**Signatory Approved (PENDING_APPROVAL → APPROVED):**
- Called by `post_approval_logic` callback when all layers approve
- Triggers full downstream cascade (stock, journal, PO update, payable record)
- `approved_by` + `approved_at` set from approval record

**Reject:**
- `rejection_reason` required
- `rejected_by` required
- Can reject from PENDING_INSPECTION or INSPECTED

**Reverse:**
- All checks from reversal pre-checks above
- Reversal reason required
- Cannot reverse if PO is FULLY_BILLED or CLOSED

---

## Journal Entry Structure on Approval

**Valuation basis: IAS 2 — landed cost capitalized.**
`unit_cost = po_line.unit_price (base currency) + proportional transport_cost + proportional load_unload_cost`
Proportion by line = line_value / total_grn_value × total_landed_cost.

```
Journal: ProcurementAccountingConfig.default_grn_journal (PURCHASE category)
Date: grn.receive_date
Narration: "Goods Receipt — {grn.grn_no} | Supplier: {supplier.name}"
Reference: grn.grn_no
External model: GoodsReceiptNote (ContentType), external_id=grn.id

Debit lines (one per ItemCategory):
  Account: ItemCategory.inventory_account
  Amount: Σ (accepted_qty × unit_cost_with_landed_costs) for lines in that category
  Description: "{category.name} — {grn.grn_no}"

Credit line (single AP line):
  Account: ProcurementAccountingConfig.default_ap_account
  Amount: Total of all debit lines (= inventory value at landed cost)
  Description: "Payable to {supplier.name} — {po.po_no}"
  SubsidiaryEntity: Supplier entity (SUPPLIER type)
```

---

## Weighted Average Valuation Logic

On each GRN approval line (in `GRNStockPostingService`):
```python
balance = WarehouseStockBalance.get_or_create(item, warehouse)
new_qty = balance.quantity + accepted_qty
new_value = balance.total_value + (accepted_qty * unit_cost)
new_avg = new_value / new_qty if new_qty > 0 else unit_cost
balance.quantity = new_qty
balance.total_value = new_value
balance.average_unit_cost = new_avg
balance.save()
```
On reversal, deduct quantity and value using the original ledger entry's unit_cost.

---

## API Endpoints

### GRN
```
POST   /inventory/grn/                    → create draft GRN
GET    /inventory/grn/                    → list GRNs (filterable by PO, status, warehouse, date range)
GET    /inventory/grn/{id}/               → detail
PATCH  /inventory/grn/{id}/               → update (DRAFT only)
DELETE /inventory/grn/{id}/               → delete (DRAFT only)

POST   /inventory/grn/{id}/lines/         → add line item
PATCH  /inventory/grn/{id}/lines/{line_id}/ → update line (DRAFT only)
DELETE /inventory/grn/{id}/lines/{line_id}/ → delete line (DRAFT only)

# CURRENT endpoints (receive-to-quarantine):
POST   /inventory/receiving/grn/{id}/submit-approval/ → DRAFT → PENDING_APPROVAL (signatory)
POST   /inventory/receiving/grn/{id}/reject/          → DRAFT|PENDING_APPROVAL → REJECTED
POST   /inventory/receiving/grn/{id}/reverse/         → reverse APPROVED GRN (blocked once QC dispositioned)
# REMOVED (routes now 404 — accept/reject moved to QC Inspection):
POST   /inventory/receiving/grn/{id}/submit-inspection/   ✗ removed
POST   /inventory/receiving/grn/{id}/inspect/             ✗ removed
```

### Stock (Read-only)
```
GET    /inventory/stock/balance/          → WarehouseStockBalance list (filter by item, warehouse)
GET    /inventory/stock/ledger/           → InventoryStockLedger list (filter by item, warehouse, date range, movement_type)
```

### Purchase Payable (Procurement)
```
GET    /procurement/payable/              → list PurchasePayableRecord
GET    /procurement/payable/{id}/         → detail with line items
GET    /procurement/payable/config/       → get company AP config
POST   /procurement/payable/config/       → setup AP account + default journal
```

---

## Execution Order

1. **New models first** — `stock_management/models.py`, `purchase_payable/models.py`
2. **Extend GRN models** — add FK fields (`journal_entry`, `payable_record`, `grn_value_base`, `is_reversed`, `reversal_of`)
3. **Migrations** — `inventory_management` and `procurement` migrations
4. **Services** (no API yet) — `grn_stock_posting_service.py`, `grn_journal_posting_service.py`, `grn_approval_service.py`
5. **GRN Utils** — `grn_utils.py` (CRUD, lifecycle actions delegating to services)
6. **Serializers + Views** — GRN, Stock, Payable
7. **URL wiring** — connect all sub-app URLs
8. **Update `procurement/models.py`** — re-export `PurchasePayableRecord`

---

## Verification

```bash
# Run existing tests to confirm no regressions
python manage.py test procurement
python manage.py test inventory_management

# Manual flow test:
# 1. Ensure ProcurementAccountingConfig is set for company (AP account + journal)
# 2. Ensure ItemCategory has inventory_account set
# 3. Create a PO (status APPROVED)
# 4. POST /inventory/grn/ → create GRN against PO
# 5. POST /inventory/grn/{id}/lines/ → add lines (check received_qty validation)
# 6. POST /inventory/grn/{id}/submit/ → status → PENDING_INSPECTION
# 7. POST /inventory/grn/{id}/inspect/ → set accepted/rejected qty
# 8. POST /inventory/grn/{id}/approve/ → check:
#    - WarehouseStockBalance quantity increased
#    - InventoryStockLedger entry created
#    - JournalEntry posted (status=POSTED, balanced DR=CR)
#    - PurchaseOrderLineItems.received_quantity updated
#    - PO status changed to PARTIALLY_RECEIVED or FULLY_RECEIVED
#    - PurchasePayableRecord created (status=OUTSTANDING)
# 9. POST /inventory/grn/{id}/reverse/ → check all effects are undone
# 10. Test partial receipt: create second GRN for same PO, verify running total
```
