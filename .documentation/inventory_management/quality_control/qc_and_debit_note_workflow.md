# QC Inspection + Debit Note — Workflow Documentation

**Last reviewed:** 2026-06-03 · branch `farhan_procurement_management`
**Apps:** `inventory_management.quality_control`, `inventory_management.stock_management`,
`procurement.purchase_debit_note`, `procurement.purchase_payable`, `accounting`.

> _As a QC inspector, I want to inspect goods that arrived into quarantine, accept the good
> ones into usable stock and reject the bad ones — and have rejections automatically raise a
> supplier debit note (or a scrap write-off) — so that inventory status and accounts payable
> always reflect physical reality._

> **Procurement-side detail:** the debit-note posting cascade (GL routing per reason, payable
> reduction) is documented from procurement's perspective in
> [`procurement/purchase_debit_note/purchase_debit_note_workflow.md`](../../procurement/purchase_debit_note/purchase_debit_note_workflow.md).
> Frontend (debit note is raised from QC, no standalone page): see
> [inventory FE doc 04](../frontend/04_quality_control_and_debit_note.md).

---

## 1. Where QC sits

QC runs **after** the GRN is approved. On GRN approval **all received quantity is booked into
the `QUARANTINE` stock bucket** and a payable is accrued for the full received value. QC then
dispositions the quarantined goods.

```mermaid
flowchart LR
    GRN[GRN APPROVED] --> Q[(QUARANTINE stock\n+ Payable OUTSTANDING)]
    Q --> QC[QC Inspection]
    QC -->|accept| A[(AVAILABLE stock)]
    QC -->|reject → return| DNR[Debit Note RETURN]
    QC -->|reject → scrap| DNS[Debit Note SCRAP]
    QC -->|conditional| DNP[Debit Note PRICE_ADJUSTMENT]
    DNR -->|posting| RAP[Reduce Payable + withdraw stock]
    DNS -->|posting| LOSS[Loss write-off + withdraw stock]
    DNP -->|posting| RAP
```

---

## 2. Data model

### `QCInspection` (`quality_control/models.py`)
| Field | Notes |
|-------|-------|
| `qc_no` | auto `{COMPANY}-QC-{YYMMDD}-{serial}` |
| `grn` (FK) | source GRN (must be `APPROVED`, not reversed) |
| `status` | `QCInspectionStatus`: DRAFT / PENDING_APPROVAL / APPROVED / REJECTED |
| `inspection_type` | `QCInspectionType`: FULL / SAMPLING |
| `inspected_by` / `inspected_at` | set on submit |
| `approved_by/at`, `rejected_by/at`, `rejection_reason` | lifecycle audit |

### `QCInspectionLine`
| Field | Notes |
|-------|-------|
| `grn_line` (FK), `item` (FK) | what is inspected |
| `received_quantity` | snapshot from the GRN line |
| `inspected_quantity`, `accepted_quantity`, `rejected_quantity` | the QC numbers |
| `disposition` | `QCLineDisposition`: ACCEPT / CONDITIONAL / REJECT_RETURN / REJECT_SCRAP |
| `defect_reason` | required when `rejected_quantity > 0` |
| `price_adjustment` | base-currency deduction for CONDITIONAL accept |

### `QCChecklistResult` (optional)
Per-line quality parameters: `parameter`, `expected`, `actual`, `result` (PASS/FAIL).

### `ProcurementDebitNote` (`procurement/purchase_debit_note/models.py`)
`debit_note_no` (auto `…-DN-…`), `grn`, `qc_inspection`, `purchase_order`, `supplier`,
`purchase_payable` (the record it reduces), `reason_type`, amounts, `status`, `journal_entry`,
`ap_account`. Lines: `ProcurementDebitNoteLineItem` (`qc_line`, `grn_line`, `item`, `quantity`,
`unit_cost`, `line_total`).

---

## 3. State machines

**QC Inspection**
```
DRAFT ──(record-result)──► DRAFT  (edit lines while DRAFT)
DRAFT ──(submit-approval)──► PENDING_APPROVAL ──(signatory approve)──► APPROVED
                                   └──(signatory / manual reject)──► REJECTED
```

**Debit Note**
```
DRAFT ──(submit-approval)──► PENDING_APPROVAL ──(signatory approve → posting cascade)──► POSTED
                                   └──(reject)──► REJECTED
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> PENDING_APPROVAL: submit-approval
    PENDING_APPROVAL --> APPROVED: signatory approve → disposition cascade
    PENDING_APPROVAL --> REJECTED: reject
    APPROVED --> [*]
```

---

## 4. Step-by-step workflow

### 4.1 Create QC from GRN
`POST /inventory/quality-control/qc/create-from-grn` `{ "grn_id": "..." }`
→ `QCInspectionService.create_from_grn`:
- validates GRN is `APPROVED` and not reversed; blocks a second open QC for the same GRN;
- seeds one `QCInspectionLine` per GRN line, defaulting `accepted_quantity = received_quantity`,
  `disposition = ACCEPT`.

### 4.2 Record inspection result
`POST /inventory/quality-control/qc/{id}/record-result` (DRAFT only) — per line set
`accepted_quantity`, `rejected_quantity`, `disposition`, `defect_reason`, `price_adjustment`.

### 4.3 Submit for approval
`POST /inventory/quality-control/qc/{id}/submit-approval` → `DRAFT → PENDING_APPROVAL`,
creates `ERPSignatoryApproval` records via the engine for `qcinspection`.

### 4.4 Signatory approval → disposition cascade (atomic)
On full approval the signatory layer calls `QCInspectionService.post_approval_logic` →
`_execute_disposition_cascade`:

```
for each line:
  accepted_quantity > 0  → QCStockDispositionService.release_to_available()
                           (QUARANTINE → AVAILABLE; two ledger rows, value preserved)
  rejected REJECT_RETURN → collect for a RETURN debit note   (stock stays in quarantine)
  rejected REJECT_SCRAP  → collect for a SCRAP debit note
  CONDITIONAL + price>0   → collect for a PRICE_ADJUSTMENT debit note
after loop:
  create one DRAFT ProcurementDebitNote per collected reason (system-created)
  set QC status APPROVED
```

> **Why rejected stock stays in quarantine:** the physical withdrawal + GL posting happen
> **atomically when the Debit Note is approved** (§4.5), so stock and GL never drift.

### 4.5 Debit Note approval → posting cascade (atomic)
`POST /procurement/debit-note/{id}/submit-approval` → signatory → `DebitNoteService.post_approval_logic`
→ `_execute_posting_cascade`:

```
per line:
  RETURN           → withdraw_for_return()  (QC_REJECT_OUT, value captured)
  SCRAP            → withdraw_for_scrap()    (QC_SCRAP_OUT)
  PRICE_ADJUSTMENT → adjust_available_value() (value-only ADJUSTMENT_OUT on AVAILABLE)
post journal:
  RETURN / PRICE_ADJUSTMENT → Dr Accounts Payable (supplier-tagged) / Cr Inventory(per category)
  SCRAP                     → Dr rejected_goods_loss_account / Cr Inventory
reduce payable:
  RETURN / PRICE_ADJUSTMENT → reduce PurchasePayableRecord by posted value
  SCRAP                     → payable UNCHANGED (internal loss)
set Debit Note → POSTED
```

---

## 5. Accounting summary

| Event | Debit | Credit | Payable effect | Stock effect |
|-------|-------|--------|----------------|--------------|
| GRN approved | Inventory (per category) | Accounts Payable | +OUTSTANDING (full received) | +QUARANTINE |
| QC accept | — | — | none | QUARANTINE → AVAILABLE |
| Debit Note RETURN posted | Accounts Payable | Inventory | **−** reduced | −QUARANTINE |
| Debit Note SCRAP posted | Rejected-goods loss | Inventory | unchanged | −QUARANTINE |
| Debit Note PRICE_ADJ posted | Accounts Payable | Inventory | **−** reduced | −AVAILABLE value only |

---

## 6. Validations

**QC line** (`QCInspectionLine.clean`)
- `accepted + rejected ≤ received`; quantities non-negative.
- `defect_reason` required when `rejected_quantity > 0`.
- A `REJECT_RETURN`/`REJECT_SCRAP` disposition requires `rejected_quantity > 0`.

**QC create** — GRN must be `APPROVED` and not reversed; no other open QC for the GRN.
**QC edit** — only while `DRAFT`.
**Disposition cascade** — re-checks `accepted + rejected ≤ received`; GRN not reversed.
**Debit Note posting** — quarantine balance must hold the rejected qty; OPEN fiscal period;
`ProcurementAccountingConfig` accounts present (`debit_note_journal`, AP, and for scrap
`rejected_goods_loss_account`).
**GRN reversal guard** — a GRN can **no longer be reversed once QC has dispositioned** its goods
(blocked in `GRNStockPostingService.post_reversal`).

---

## 7. Services (where the logic lives)

| Service | File | Responsibility |
|---------|------|----------------|
| `QCInspectionService` | `quality_control/utils/qc_inspection_service.py` | lifecycle + `_execute_disposition_cascade` |
| `QCStockDispositionService` | `quality_control/utils/qc_stock_service.py` | release / withdraw / value-adjust stock |
| `QCUtils` | `quality_control/utils/qc_utils.py` | request-scoped CRUD for the ViewSet |
| `DebitNoteService` | `procurement/purchase_debit_note/utils/debit_note_service.py` | create from QC + `_execute_posting_cascade` |
| `DebitNoteJournalPostingService` | `procurement/purchase_debit_note/utils/debit_note_journal_service.py` | builds & posts the GL journal |

**Signatory registration:** `system_manager/signatory_layer/erp_signatory_approval/utils.py`
maps `qcinspection` → `QCInspectionService` and `procurementdebitnote` → `DebitNoteService`
in `post_signatory_approval_business_logic` / `..._reject_...` / `get_main_status`.

---

## 8. User stories

- _As a QC inspector_, I create a QC from an approved GRN, mark 95 accepted / 5 rejected
  (damaged), submit, and on approval the 95 become AVAILABLE while a debit note is raised for the 5.
- _As an accountant_, when the return debit note is approved I see AP reduced and inventory
  credited by exactly the quarantine value withdrawn — GL and stock agree.
- _As a store manager_, I can see quarantine vs available quantities per item/warehouse and know
  quarantine is not issuable.
- _As an auditor_, every movement is an append-only ledger row linked to its GRN/QC/Debit-Note and journal.

---

## 9. Tests

`tests/inventory_management_test/test_qc_workflow.py` (service-level, journal mocked):
receive-to-quarantine, accept→available, reject→return (debit note + payable reduction),
scrap (no payable reduction), reversal-blocked-after-QC. GRN suite:
`tests/inventory_management_test/test_grn_workflow.py`.

---

## 10. What's NOT built yet / TODO

- **CONDITIONAL rework loop** beyond the price-adjustment debit note (e.g. send-for-rework state).
- **QCChecklistResult templates** — checklist rows can be stored but there is no reusable
  `QCTemplate`/`QCParameter` master seeding them per item category yet.
- **Re-inspection** after a rejected QC document is supported (a new QC can be created since the
  old one is `REJECTED`), but there is no explicit "re-open" transition.

---

### 🔧 Updating this doc
Changed a disposition, movement type, or the posting rules? Update §4–§6 here, the accounting
table (§5), and the parent [inventory README](../README.md) summary. Refresh `Last reviewed`.
Source of truth: `quality_control/models.py`, `quality_control/utils/*`,
`procurement/purchase_debit_note/utils/*`.
