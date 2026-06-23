# Procurement Transaction Log — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.transaction_log`, written by every procurement feature.

> _As an auditor or developer, I want a single timestamped event stream for the whole procurement
> chain — raise → RFQ → quotation → CS → PO → vendor bill — so I can reconstruct exactly what happened,
> when, and by whom, even after the underlying documents are cancelled or deleted._

---

## 1. Context

`ProcurementTransactionLog` is the procurement-specific **event/audit stream** (distinct from the
generic `audit.CRUDLog` field-diff history). Every significant action across the procurement apps
writes one row via the static helper `TransactionLogUtils.log(...)`, which **silently swallows
exceptions** so a logging failure can never roll back the business transaction.

```mermaid
flowchart LR
    RPO[Raise] --> LOG[(ProcurementTransactionLog)]
    RFQ[RFQ/CS] --> LOG
    PO[Purchase Order] --> LOG
    VB[Vendor Bill] --> LOG
    LOG -->|fetch / procurement-chain| API[Read API]
```

**Source files:** [`procurement/transaction_log/models.py`](../../../procurement/transaction_log/models.py),
`transaction_log/utils/transaction_log_utils.py`, `transaction_log/views/transaction_log_views.py`.
Router: `transaction-log/`.

---

## 2. Data model — `ProcurementTransactionLog`

| Field | Type | Notes |
|-------|------|-------|
| `transaction_type` | char(40) `TransactionType` | the event kind (see §3) |
| `raised_for_po` / `rfq` / `supplier_quotation` / `comparison` / `purchase_order` / `vendor_bill` | FK (SET_NULL, nullable) | chain links; **all SET_NULL** so the log survives object deletion |
| `description` | text | human-readable summary |
| `performed_by` | FK → `EmployeeModelSnapshot` (SET_NULL) | actor (null = System) |
| `performed_at` | datetime | auto |
| `metadata` | JSON | extra context (old/new status, supplier names, PO numbers, …) |
| `ip_address` | generic IP | request origin |

> All chain FKs are nullable and `SET_NULL` by design — cancelled/deleted procurement objects never
> orphan or cascade-delete log rows.

---

## 3. Event types (`TransactionType`)

The enum is the canonical list of procurement events:

| Group | Values |
|-------|--------|
| Raise | `RAISED_FOR_PO` |
| RFQ | `RFQ_RAISED_FROM_REQ`, `RFQ_RAISED_FROM_PO`, `RFQ_PUBLISHED`, `RFQ_CANCELLED` |
| Quotation | `QUOTATION_CREATED`, `QUOTATION_SUBMITTED`, `QUOTATION_CANCELLED` |
| Comparison (CS) | `CS_CREATED`, `LINE_AWARDED`, `CS_SUBMITTED`, `CS_APPROVED`, `CS_REJECTED`, `CS_CANCELLED` |
| Purchase Order | `PO_CREATED_DIRECT`, `PO_CREATED_FROM_CS`, `PO_SUBMITTED`, `PO_APPROVED`, `PO_REJECTED`, `PO_SUPPLIER_ASSIGNED`, `PO_CANCELLED`, `PO_CLOSED` |
| Vendor Bill | `BILL_CREATED`, `BILL_UPDATED`, `BILL_SUBMITTED`, `BILL_POSTED`, `BILL_REJECTED`, `BILL_REVERSED` |

---

## 4. Writing entries — `TransactionLogUtils.log(...)`

Called from every feature's utils/service. Signature (keyword-driven):
`log(transaction_type, description, request=None, raised_for_po=None, rfq=None,
supplier_quotation=None, comparison=None, purchase_order=None, vendor_bill=None, metadata=None,
performed_by=None)`. It resolves `ip_address` from the request and is **best-effort** (exceptions are
caught and logged, never re-raised).

---

## 5. API surface (read-only)

Mounted at `/api/procurement/transaction-log/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `transaction-log/fetch/` | list events; filter by type / chain object / date |
| GET | `transaction-log/{id}/procurement-chain/` | the full chain context for one event |

### TypeScript contract

```ts
export type ProcurementTransactionType =
  | 'RAISED_FOR_PO'
  | 'RFQ_RAISED_FROM_REQ' | 'RFQ_RAISED_FROM_PO' | 'RFQ_PUBLISHED' | 'RFQ_CANCELLED'
  | 'QUOTATION_CREATED' | 'QUOTATION_SUBMITTED' | 'QUOTATION_CANCELLED'
  | 'CS_CREATED' | 'LINE_AWARDED' | 'CS_SUBMITTED' | 'CS_APPROVED' | 'CS_REJECTED' | 'CS_CANCELLED'
  | 'PO_CREATED_DIRECT' | 'PO_CREATED_FROM_CS' | 'PO_SUBMITTED' | 'PO_APPROVED' | 'PO_REJECTED'
  | 'PO_SUPPLIER_ASSIGNED' | 'PO_CANCELLED' | 'PO_CLOSED'
  | 'BILL_CREATED' | 'BILL_UPDATED' | 'BILL_SUBMITTED' | 'BILL_POSTED' | 'BILL_REJECTED' | 'BILL_REVERSED'

export interface ProcurementTransactionLogRow {
  id: string
  transaction_type: ProcurementTransactionType
  description: string
  performed_by: string | null
  performed_at: string
  metadata: Record<string, unknown> | null
}
```

---

## 6. What's NOT built yet / TODO (keep honest)

- **No write API** — entries are created only programmatically by procurement services.
- **Debit Note / Payable events** are not yet in `TransactionType` (those rely on `CRUDLog` +
  signatory history); add `DN_*` / `PAYABLE_*` types if a unified stream is desired.

---

### 🔧 Updating this doc
When you add a `TransactionType` value or a new chain FK, update §2/§3 and refresh **Last reviewed**.
Enum source: `transaction_log/models.py`; writer: `transaction_log/utils/transaction_log_utils.py`.
