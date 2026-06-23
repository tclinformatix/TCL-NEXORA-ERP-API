# 04 · Quality Control & Debit Note — Frontend Guide

> Backend reference: [`../quality_control/qc_and_debit_note_workflow.md`](../quality_control/qc_and_debit_note_workflow.md).
> QC and Debit Note are both **Approval Documents** — read the
> [universal Document UX pattern](00_foundation.md#6-the-universal-document-ux-pattern) first.

---

## 1. Overview & where it fits

After a GRN lands goods in **QUARANTINE**, a **QC Inspection** decides what happens to them. Each QC
line gets a **disposition**; on QC approval the cascade reclassifies stock and, for rejected/conditional
lines, **auto-creates a procurement Debit Note** (a vendor claim). The Debit Note is then submitted &
approved on its own, posting the GL and reducing the payable.

```mermaid
flowchart TD
    GRN[GRN APPROVED → QUARANTINE] --> QC[QC Inspection DRAFT]
    QC -->|record per-line dispositions| QC2[lines set]
    QC2 -->|submit-approval → signatory| QCA[QC APPROVED cascade]
    QCA -->|ACCEPT| AVAIL[QUARANTINE → AVAILABLE]
    QCA -->|REJECT_RETURN| DNR[Debit Note RETURN draft]
    QCA -->|REJECT_SCRAP| DNS[Debit Note SCRAP draft]
    QCA -->|CONDITIONAL + price_adj| DNP[Debit Note PRICE_ADJUSTMENT draft]
    DNR --> DNflow["Debit Note: submit → approve → POSTED"]
    DNS --> DNflow
    DNP --> DNflow
```

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| **Master data** | Items/categories already used on the GRN | QC lines mirror GRN lines |
| **Configuration** | `ERPSignatoryEngine` rows for `qcinspection` **and** `procurementdebitnote` | both documents are signatory-approved |
| | `ProcurementAccountingConfig`: debit-note journal + returns/loss accounts; OPEN `FiscalPeriod` | Debit Note GL posting on approval |
| **Upstream / cross-module** | A GRN in status **APPROVED** with goods sitting in **QUARANTINE** | QC is created **from** that GRN (`create-from-grn`) |
| | The Debit Notes are **system-created** by QC approval | the FE does not create a Debit Note manually — it lists/links/submits them |

---

## 3. Backend & cross-module integration underneath

- `create-from-grn` builds a DRAFT QC with one line per GRN line (received qty pre-filled).
- `record-result` writes per-line `inspected/accepted/rejected` quantities + `disposition` + optional
  `price_adjustment` + checklist results (still DRAFT).
- **QC approval cascade** (signatory completes): ACCEPT lines move stock `QUARANTINE → AVAILABLE`
  (`QC_RELEASE_*`); reject lines stay in QUARANTINE and **spawn Debit Notes** in procurement —
  `REJECT_RETURN → RETURN`, `REJECT_SCRAP → SCRAP`, `CONDITIONAL` w/ price adj → `PRICE_ADJUSTMENT`
  (`is_system_created=true`, status DRAFT, linked back to QC + GRN).
- **Debit Note** lifecycle posts GL on approval and auto-advances to **POSTED**, reducing the payable.

---

## 4. Variable glossary

**QC header:** `qc_no`, `status`(+`status_display`), `inspection_type` `FULL|SAMPLING`(+display),
`grn`(+`grn_no`), `supplier_name`, `warehouse_name`, `overall_remarks`, `inspected_by`(+`_name`),
`inspected_at`, `approved_*`/`rejected_*`, `line_items`.

**QC line:** `line_no`, `grn_line`(+`grn_line_no`), `item`(+`item_name`,`item_sku`),
`received_quantity`, `inspected_quantity`, `accepted_quantity`, `rejected_quantity`,
**`disposition`** `ACCEPT|CONDITIONAL|REJECT_RETURN|REJECT_SCRAP`(+display), `defect_reason`,
`price_adjustment`, `remarks`, `checklist_results[]` (`parameter`, `expected`, `actual`,
`result` `PASS|FAIL`).

**Debit Note header:** `debit_note_no`, `status` `DRAFT|PENDING_APPROVAL|APPROVED|POSTED|REJECTED`,
`reason_type` `RETURN|SCRAP|PRICE_ADJUSTMENT`(+display), `grn`(+`grn_no`), `qc_inspection`(+`qc_no`),
`purchase_order`, `supplier`(+`supplier_name`), `purchase_payable`, amounts
(`gross_amount`,`tax_amount`,`total_amount`,`currency`,`exchange_rate`,`total_amount_base`),
`journal_entry`(+`journal_doc_no`), `ap_account`, `remarks`. **Lines:** `qc_line`, `grn_line`, `item`,
`quantity`, `unit_cost`, `gross_amount`, `tax_amount`, `line_total`.

---

## 5. Status machines & button matrices

**QC Inspection** — standard doc lifecycle `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED`). No
reverse. While DRAFT the user repeatedly calls `record-result` to set lines, then `submit-approval`.
**Debit Note** — `DRAFT → PENDING_APPROVAL → APPROVED → POSTED` (`→ REJECTED`). POSTED is terminal &
read-only. Submit / Reject only (no reverse here).

```mermaid
stateDiagram-v2
    direction LR
    [*] --> DRAFT
    DRAFT --> DRAFT: record-result (QC) / edit (DN)
    DRAFT --> PENDING_APPROVAL: submit-approval
    DRAFT --> REJECTED: reject
    PENDING_APPROVAL --> APPROVED: signatory
    PENDING_APPROVAL --> REJECTED: reject
    APPROVED --> POSTED: auto (Debit Note only — posts GL)
```

Button matrix: **DRAFT** → edit/record-result + Submit + Reject; **PENDING_APPROVAL** → Reject only;
**APPROVED/POSTED/REJECTED** → read-only.

---

## 6. Screens to build

### 6.1 QC
- **List:** filters `status`, `grn`, `date_from/date_to`; columns QC No, GRN No, Supplier, Warehouse,
  Inspection type, Inspected by, Line count, Status.
- **Create:** a "Create QC from GRN" picker (choose an APPROVED GRN with quarantine stock) →
  `create-from-grn`.
- **Detail / inspect:** the heart of the feature — a line grid where each row shows
  received_quantity and lets the inspector enter **inspected/accepted/rejected** and pick a
  **disposition**; conditional fields: `defect_reason` (required if rejected > 0), `price_adjustment`
  (CONDITIONAL), optional checklist parameters. "Save inspection" → `record-result` (can be repeated).
  Then Submit. Show the GRN link and, after approval, links to spawned Debit Notes.

### 6.2 Debit Note
- **List:** filters `status`, `grn`, `supplier`, `reason_type`; columns DN No, Reason, GRN No, QC No,
  Supplier, Total (base), Status.
- **Detail:** header (reason, linked GRN/QC/PO/payable, amounts, journal once posted) + line table.
  Actions: Submit (DRAFT), Reject (DRAFT/PENDING). No create form — these arrive system-created from QC;
  the user's job is review → submit → (signatory) approve → auto-POSTED.

---

## 7. Exact API contracts

### 7.1 QC Inspection — prefix `quality-control/qc/`
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `quality-control/qc/fetch/` | `?status=&grn=&date_from=&date_to=` |
| GET | `quality-control/qc/{id}/detail/` | — |
| POST | `quality-control/qc/create-from-grn/` | `{ grn_id }` → `{ message, data: QCDetail }` |
| POST | `quality-control/qc/{id}/record-result/` | `QCRecordResult` |
| POST | `quality-control/qc/{id}/submit-approval/` | `{}` |
| POST | `quality-control/qc/{id}/reject/` | `{ rejection_reason }` |

```ts
export type QCDisposition = 'ACCEPT' | 'CONDITIONAL' | 'REJECT_RETURN' | 'REJECT_SCRAP'

export interface QCRecordResult {
  inspection_type?: 'FULL' | 'SAMPLING'
  overall_remarks?: string
  inspected_by_id?: string
  lines: Array<{
    line_id: string
    inspected_quantity?: number
    accepted_quantity?: number
    rejected_quantity?: number
    disposition?: QCDisposition
    defect_reason?: string        // required if rejected_quantity > 0
    price_adjustment?: number     // for CONDITIONAL
    remarks?: string
  }>
}

export interface QCLine {
  id: string; line_no: number; grn_line: string; grn_line_no: number
  item: string; item_name: string; item_sku: string
  received_quantity: string; inspected_quantity: string
  accepted_quantity: string; rejected_quantity: string
  disposition: QCDisposition | null; disposition_display: string | null
  defect_reason: string | null; price_adjustment: string; remarks: string | null
  checklist_results: Array<{
    id: string; parameter: string; expected: string | null; actual: string | null
    result: 'PASS' | 'FAIL'; result_display: string
  }>
}

export interface QCDetail {
  id: string; qc_no: string; status: DocStatus; status_display: string
  inspection_type: 'FULL' | 'SAMPLING'; inspection_type_display: string
  grn: string; grn_no: string; supplier_name: string | null; warehouse_name: string | null
  overall_remarks: string | null
  inspected_by: string | null; inspected_by_name: string | null; inspected_at: string | null
  approved_by: string | null; approved_by_name: string | null; approved_at: string | null
  rejected_by: string | null; rejected_at: string | null; rejection_reason: string | null
  created_at: string; last_updated_at: string
  line_items: QCLine[]
}
```

### 7.2 Debit Note — prefix `…/api/procurement/debit-note/` (note: **procurement**, not inventory)
| Method | Path | Body / Query |
|--------|------|--------------|
| GET | `debit-note/fetch/` | `?status=&grn=&supplier=&reason_type=` |
| GET | `debit-note/{id}/detail/` | — |
| POST | `debit-note/{id}/submit-approval/` | `{}` |
| POST | `debit-note/{id}/reject/` | `{ rejection_reason }` |

```ts
export type DebitNoteStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'POSTED' | 'REJECTED'
export type DebitNoteReason = 'RETURN' | 'SCRAP' | 'PRICE_ADJUSTMENT'

export interface DebitNoteDetail {
  id: string; debit_note_no: string; status: DebitNoteStatus; status_display: string
  reason_type: DebitNoteReason; reason_type_display: string
  grn: string; grn_no: string; qc_inspection: string | null; qc_no: string | null
  purchase_order: string | null; supplier: string; supplier_name: string
  purchase_payable: string | null
  gross_amount: string; tax_amount: string; total_amount: string
  currency: string | null; exchange_rate: string; total_amount_base: string
  journal_entry: string | null; journal_doc_no: string | null; ap_account: string | null
  remarks: string | null; rejected_at: string | null; rejection_reason: string | null
  created_at: string; last_updated_at: string
  line_items: Array<{
    id: string; line_no: number; qc_line: string | null; grn_line: string; item: string
    item_name: string; item_sku: string
    quantity: string; unit_cost: string; gross_amount: string; tax_amount: string; line_total: string
  }>
}
```

---

## 8. Workflow

```mermaid
sequenceDiagram
    actor QCO as QC officer
    participant FE
    participant QCAPI as QC API
    participant DNAPI as Debit Note API
    QCO->>FE: pick APPROVED GRN
    FE->>QCAPI: POST create-from-grn/ {grn_id}
    QCO->>FE: set dispositions per line
    FE->>QCAPI: POST {id}/record-result/
    QCO->>FE: Submit
    FE->>QCAPI: POST {id}/submit-approval/  (→ signatory → APPROVED cascade)
    Note over QCAPI: ACCEPT → AVAILABLE; REJECT/COND → Debit Note(s) created
    FE->>DNAPI: GET debit-note/fetch/?grn=...  (find spawned DNs)
    QCO->>FE: open DN → Submit → (signatory) → POSTED
    FE->>DNAPI: POST {id}/submit-approval/
```

---

## 9. Client-side validation & edge cases

- Per QC line: `accepted_quantity + rejected_quantity ≤ received_quantity`; `defect_reason` required when
  `rejected_quantity > 0`; `REJECT_RETURN`/`REJECT_SCRAP` require `rejected_quantity > 0`.
- `record-result` is repeatable while DRAFT — autosave or explicit "Save" both fine; re-fetch after.
- After QC `submit-approval` returns 200, status is PENDING_APPROVAL; the stock reclass + Debit Notes
  only exist **after** signatory approval — poll/re-fetch, then query `debit-note/fetch/?grn=`.
- Debit Note has **no create endpoint** — never build a "New Debit Note" button; only list/review/submit.
- POSTED debit notes are immutable; hide all actions.
