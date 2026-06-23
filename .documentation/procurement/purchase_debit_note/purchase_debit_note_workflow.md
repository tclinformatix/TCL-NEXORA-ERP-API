# Purchase Debit Note (Supplier Return / Scrap) — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.purchase_debit_note`, raised by `inventory_management.quality_control`
(QC dispositions), with hand-offs to `inventory_management` (stock), `procurement.purchase_payable`,
`accounting`, `system_manager.signatory_layer`.

> _As a QC/procurement officer, when received goods are rejected, I want the rejection to flow through
> to accounting (reduce what we owe the supplier) and to inventory (withdraw the quarantined stock) in
> one auditable, signatory-approved document — so the books and the warehouse always agree._

This is the procurement-side companion to the
[QC + Debit Note workflow](../../inventory_management/quality_control/qc_and_debit_note_workflow.md),
which documents the QC inspection that *raises* the debit note.

---

## 1. Context

A `ProcurementDebitNote` is **system-created** by a QC inspection disposition — it is never entered
manually. It captures the financial + stock consequence of rejecting goods and is **posted**
(stock + GL + payable) only after signatory approval.

```mermaid
flowchart TD
    QC[QC Inspection APPROVED\nreject/scrap/conditional lines] -->|create_for_qc_*| DN[Debit Note DRAFT]
    DN -->|submit-approval| PA[PENDING_APPROVAL]
    PA -->|signatory approve → post_approval_logic| CAS[_execute_posting_cascade]
    CAS --> S1[A. Withdraw stock per reason]
    CAS --> S2[B. Post GL journal]
    CAS --> S3[C. Reduce payable - except SCRAP]
    CAS --> POSTED[POSTED]
    PA -->|reject| REJ[REJECTED]
```

**Source files**
| Concern | File |
|---------|------|
| Models | [`procurement/purchase_debit_note/models.py`](../../../procurement/purchase_debit_note/models.py) |
| Service (create + post) | [`purchase_debit_note/utils/debit_note_service.py`](../../../procurement/purchase_debit_note/utils/debit_note_service.py) |
| ViewSet | `purchase_debit_note/views/debit_note_views.py` |
| Router | `procurement/urls.py` → includes `purchase_debit_note.urls` → `debit-note/` |
| GL routing | `ProcurementAccountingConfig` (see [purchase_payable](../purchase_payable/purchase_payable_workflow.md)) |

---

## 2. Data model

### `ProcurementDebitNote`
| Field | Type | Notes |
|-------|------|-------|
| `debit_note_no` | char(50) unique | auto `{COMPANY_SHORT}-DN-{YYMMDD}-{serial}` |
| `company` | FK → `CompanyModelSnapShot` (PROTECT) | scoping |
| `grn` | FK → `GoodsReceiptNote` (PROTECT) | the receipt being debited |
| `qc_inspection` | FK → `quality_control.QCInspection` (PROTECT, nullable) | the inspection that raised it |
| `purchase_order` | FK → `PurchaseOrder` (PROTECT) | chain |
| `supplier` | FK → `Supplier` (PROTECT) | the debited supplier |
| `purchase_payable` | FK → `PurchasePayableRecord` (SET_NULL) | the payable this note reduces |
| `reason_type` | `DebitNoteReasonType` | `RETURN` / `SCRAP` / `PRICE_ADJUSTMENT` |
| `gross_amount` / `tax_amount` / `total_amount` (+ `_base`) | decimal | recomputed at posting from actual stock value moved |
| `currency` / `exchange_rate` | FK / decimal | |
| `status` | `DebitNoteStatus` | see §3 |
| `journal_entry` | FK → `JournalEntry` (PROTECT, nullable) | the posted GL entry |
| `ap_account` | FK → `Account` (PROTECT, nullable) | snapshot of the AP account debited |
| `is_system_created` | bool default True | always true |
| `rejected_at` / `rejection_reason` | datetime / text | document rejection |

### `ProcurementDebitNoteLineItem`
One row per rejected line: `qc_line`, `grn_line`, `item`, `quantity`, `unit_cost`, `gross_amount`,
`tax_amount`, `line_total`. `unique_together (debit_note, line_no)`.

---

## 3. State machine

`DebitNoteStatus` (`purchase_debit_note/models.py:25`):

```
DRAFT ──submit-approval──► PENDING_APPROVAL ──(signatory approve)──► [posting cascade] ──► POSTED
                                  │
                                  └──(signatory reject)──► REJECTED
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT: create_for_qc_* (QC disposition)
    DRAFT --> PENDING_APPROVAL: submit_for_approval
    PENDING_APPROVAL --> POSTED: post_approval_logic → _execute_posting_cascade
    PENDING_APPROVAL --> REJECTED: post_rejection_logic
```

> Note: `APPROVED` is a defined enum value, but the posting cascade runs **directly on signatory
> approval** and sets the terminal `POSTED` status — there is no resting `APPROVED` state in the
> current flow. `post_approval_logic` → `_execute_posting_cascade` → `POSTED`.

`DebitNoteReasonType`: `RETURN` (return to vendor) · `SCRAP` (write-off) · `PRICE_ADJUSTMENT`
(conditional accept / value-only reduction).

---

## 4. Step-by-step

### 4.1 Creation (QC-driven)
The QC inspection's approved disposition calls one of:
- `create_for_qc_returns(qc, return_lines, employee)` → `RETURN`
- `create_for_qc_scrap(qc, scrap_lines, employee)` → `SCRAP`
- `create_for_qc_price_adjustments(qc, conditional_lines, employee)` → `PRICE_ADJUSTMENT`

All funnel into `create_for_qc_lines(...)`, which creates the `DRAFT` debit note + line items (one per
QC line), seeding `gross_amount`/`total_amount` from line totals and linking the GRN/PO/supplier/payable.

### 4.2 Submit — `POST debit-note/{id}/submit-approval/`
`submit_for_approval`: only `DRAFT` → `PENDING_APPROVAL`; creates signatory approvals via
`ERPSignatoryEngine` / `ERPSignatoryApproval.create_approvals_for_task`.

### 4.3 Approve → posting cascade (`_execute_posting_cascade`)
On final signatory approval, `post_approval_logic` runs the cascade (`@transaction.atomic`):

**A. Stock effect (per reason, per line with a `qc_line`):**
| Reason | Stock service call | Effect |
|--------|--------------------|--------|
| `RETURN` | `withdraw_for_return(qc_line, qty, approver)` | remove qty from **QUARANTINE** stock |
| `SCRAP` | `withdraw_for_scrap(qc_line, qty, approver)` | remove qty from **QUARANTINE** stock (write-off) |
| `PRICE_ADJUSTMENT` | `adjust_available_value(qc_line, line_total, approver)` | **value-only** reduction of AVAILABLE stock |

Each call returns the exact base value moved (captured in `line_values`).

**B. GL journal** (`post_debit_note_journal`):
| Reason | GL posting |
|--------|-----------|
| `RETURN` / `PRICE_ADJUSTMENT` | **Dr Accounts Payable / Cr Inventory** (per item category, or `purchase_returns_account` override) |
| `SCRAP` | **Dr `rejected_goods_loss_account` (loss) / Cr Inventory** |

**C. Reduce payable** (`_reduce_payable`): for `RETURN`/`PRICE_ADJUSTMENT` only, decrements the linked
`PurchasePayableRecord`'s `gross_amount`/`total_amount`/`total_amount_base` (floored at zero). **SCRAP
leaves the payable unchanged** — it is an internal loss, not a supplier claim.

**D. Finalize:** set `POSTED`, attach `journal_entry`, and rewrite the debit-note amounts from the
actual posted total.

### 4.4 Reject — `POST debit-note/{id}/reject/`
`post_rejection_logic` (signatory): set `REJECTED` + `rejected_at`. No stock/GL effect.

---

## 5. Validations / guards

| Guard | Where | Rule |
|-------|-------|------|
| Submit only DRAFT | `submit_for_approval` | non-DRAFT cannot be submitted |
| Stock only from QUARANTINE | stock services | RETURN/SCRAP withdraw quarantined stock seeded by GRN receipt |
| SCRAP payable invariant | `_execute_posting_cascade` | SCRAP never reduces the payable |
| Payable floor | `_reduce_payable` | reduced amounts cannot go below zero |
| Atomic posting | `@transaction.atomic` | stock + GL + payable commit together |

---

## 6. Cross-module integration

| Module | Direction | What flows |
|--------|-----------|------------|
| `inventory_management.quality_control` | in | QC disposition raises the debit note (`qc_inspection`, `qc_line`) |
| `inventory_management` (stock) | out | withdraws QUARANTINE qty / reduces AVAILABLE value |
| `procurement.purchase_payable` | out | reduces the linked payable (except SCRAP) |
| `accounting` | out | posts the GL journal via `ProcurementAccountingConfig` accounts/journal |
| `system_manager.signatory_layer` | both | drives `PENDING_APPROVAL → POSTED/REJECTED` |

---

## 7. API surface

Mounted at `/api/procurement/debit-note/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `debit-note/fetch/` | list (read-mostly); company-scoped + filters |
| GET | `debit-note/{id}/detail/` | full detail + lines + chain |
| POST | `debit-note/{id}/submit-approval/` | DRAFT → PENDING_APPROVAL |
| POST | `debit-note/{id}/reject/` | → REJECTED (body `{ rejection_reason }`) |

> There is **no create endpoint** — creation is QC-driven. Approval/posting are signatory-driven.

### TypeScript contracts

```ts
export type DebitNoteStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'POSTED' | 'REJECTED'
export type DebitNoteReason = 'RETURN' | 'SCRAP' | 'PRICE_ADJUSTMENT'

export interface RejectDebitNoteInput { rejection_reason: string }
```

---

## 8. What's NOT built yet / TODO (keep honest)

- **No manual debit-note entry UI/endpoint** — debit notes are QC-driven only.
- **No resting `APPROVED` state** — approval immediately posts; the enum value exists but is unused in
  the live flow.
- **Tax handling is minimal** — `tax_amount` is carried for visibility; the GL legs focus on AP +
  inventory/loss, not VAT reversal.

---

### 🔧 Updating this doc
When you change `DebitNoteStatus`/`DebitNoteReasonType`, the posting cascade, or GL routing: update
§3/§4.3 and refresh **Last reviewed**. Enums in `purchase_debit_note/models.py`; cascade in
`debit_note_service._execute_posting_cascade`. Keep the QC-side doc in sync.
