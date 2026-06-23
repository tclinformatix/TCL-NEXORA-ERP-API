# Requisition → Raised-For-PO — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.purchase_order` (the `RequisitionRaisedForPO` bridge), with hand-offs
to `requisition_management`, `procurement.quotation` (RFQ), and `procurement.purchase_order`
(PurchaseOrder).

> _As a procurement officer, I want to "claim" an approved requisition (or just some of its lines)
> into the procurement pipeline — so that I can drive it to a PO directly, or send it out for
> competitive quotation first, without ever ordering more than the requisition approved._

---

## 1. Context

`RequisitionRaisedForPO` is the **bridge** between the demand side (`requisition_management`) and the
buying side (`procurement`). It does not buy anything itself — it records the intent to procure a
requisition's line items and tracks that intent through to PO approval.

```mermaid
flowchart LR
    REQ[Requisition APPROVED] -->|raise-for-po| RPO[RequisitionRaisedForPO PENDING]
    RPO -->|Flow A: from_raised_po| PO[PurchaseOrder]
    RPO -->|Flow B: RFQ| RFQ[RFQ] --> CS[Comparison] --> PO
    PO -->|created| RPO2[RPO PO_CREATED]
    PO -->|all POs approved| RPO3[RPO PO_APPROVED]
```

**Source files**
| Concern | File |
|---------|------|
| Model | [`procurement/purchase_order/models.py`](../../../procurement/purchase_order/models.py) (`RequisitionRaisedForPO`, lines 14–82) |
| ViewSet | [`purchase_order/views/requisition_raised_for_po_views.py`](../../../procurement/purchase_order/views/requisition_raised_for_po_views.py) |
| Business logic | [`purchase_order/utils/requisition_raised_for_po_utils.py`](../../../procurement/purchase_order/utils/requisition_raised_for_po_utils.py) |
| Router mount | [`procurement/urls.py`](../../../procurement/urls.py) → `purchase-order/raised-for-po/` |

---

## 2. Data model — `RequisitionRaisedForPO`

| Field | Type | Notes |
|-------|------|-------|
| `requisition_no` | FK → `Requisition` (PROTECT) | the requisition being raised; despite the name it stores the **requisition object**, not a string |
| `requisition_line_items` | M2M → `RequisitionLineItem` | the subset of lines pulled into procurement |
| `status` | char(20) `RAISED_FOR_PO_STATUS` | default `PENDING`; see §3 |
| `remarks` | text (nullable) | optional notes (appended on re-raise) |
| `created_by` / `last_updated_by` (+ timestamps) | FK `EmployeeModelSnapshot` | audit |

**DB constraint — one active raise per requisition:**
```python
UniqueConstraint(fields=['requisition_no'], condition=~Q(status='CANCELLED'),
                 name='unique_active_raise_per_requisition')
```
A requisition can have at most one non-cancelled raise. Re-raising the same requisition therefore
**adds new lines to the existing raise** rather than creating a second record (see §4.3).

> The parent `Requisition.raised_for_purchase_order` boolean flag is set `True` when a raise is
> created and reset to `False` when the last raise for that requisition is deleted.

---

## 3. State machine

`RequisitionRaisedForPO.RAISED_FOR_PO_STATUS` (`models.py:16`):

```
PENDING ──(RFQ floated)──► RFQ ──┐
   │                              ├──► PO_CREATED ──(all child POs approved)──► PO_APPROVED
   └──(PO created directly)───────┘
   └──► CANCELLED  (releases the requisition for a fresh raise)
```

```mermaid
stateDiagram-v2
    [*] --> PENDING: raise_for_po
    PENDING --> RFQ: RFQ published (quotation module)
    PENDING --> PO_CREATED: PO created (from_raised_po)
    RFQ --> PO_CREATED: PO created from CS award
    PO_CREATED --> PO_APPROVED: all child POs APPROVED/CANCELLED
    PENDING --> CANCELLED
    RFQ --> CANCELLED
```

**Who moves the status?**
- `PENDING` is set on create (`raise_for_po`).
- `PENDING → PO_CREATED`: set inside `PurchaseOrderUtils.create_po` when `po_creation_type =
  'from_raised_po'`.
- `→ RFQ`: set by the quotation module when an RFQ is published against the raise.
- `PO_CREATED → PO_APPROVED`: set by `PurchaseOrderUtils.post_approval_logic` once **every** child PO
  of the raise is `APPROVED`/`CANCELLED` (`raised_for_po.purchase_orders` aggregate check).
- `CANCELLED`: releases the unique-active constraint so the requisition can be re-raised.

Upstream requisition lifecycle (`requisition_management`):
`DRAFT → SUBMITTED → APPROVED → RECIEVED` (or `REJECTED`). **Only an `APPROVED` requisition can be
raised** (`raise_for_po` guard).

---

## 4. Step-by-step workflow

### 4.1 List — `GET purchase-order/raised-for-po/fetch/`
`fetch_raised_for_po`. Company-scoped via `requisition_no__project__project_type__company`. Filters:
`status` (comma-separated), `requisition`, `date_from`, `date_to`, `search` (req-no / status). Also
returns a `statistics` block (`get_fetch_statistics`) with `total_count` + per-status `status_breakdown`.

### 4.2 Detail — `GET .../{id}/detail/`
`get_raised_for_po_detail` → `RequisitionRaisedForPODetailSerializer`. Access-guarded by
`SystemManager.validate_user_access`.

### 4.3 Raise — `POST .../raise-for-po/`
`raise_for_po(payload)` (`@transaction.atomic`). Body:
- `requisition_id` (required), `raise_entire` (bool, default `true`), `line_item_ids` (required when
  `raise_entire=false`), `remarks` (optional).

Logic:
1. Company permission + requisition existence/ownership check; requisition must be `APPROVED`.
2. Resolve lines: all (`raise_entire`) or the validated subset (each id must belong to the requisition).
3. `select_for_update` the existing non-cancelled raise (if any):
   - **Existing raise** → reject any line already in it (duplicate guard), `add()` only the new lines,
     append remarks. `action_type='UPDATE'`.
   - **No raise** → `create()` a new `PENDING` record and `set()` the lines. `action_type='CREATE'`.
4. Tag `Requisition.raised_for_purchase_order = True`.
5. `AuditLogMixin.log_action` + `TransactionLogUtils.log(RAISED_FOR_PO)`.
6. Return `201` with the detail payload.

### 4.4 Update — `PUT/PATCH .../{id}/update/`
`update_raised_for_po`. **Only `PENDING`** records are editable. Replaces the M2M selection
(`line_item_ids` cannot be empty; all must belong to the requisition) and/or updates `remarks`.
Computes a field-level diff for the audit log.

### 4.5 Delete — `DELETE .../{id}/delete/`
`delete_raised_for_po`. **Only `PENDING`**. Deletes the record and resets
`Requisition.raised_for_purchase_order` to `False` when no raises remain. `ProtectedError` → 400.

### 4.6 History — `GET .../{id}/status-history/`
`get_status_history`. Returns a dedicated `status_timeline` (every `status` field change with
from/to/actor/timestamp) plus the full `CRUDLog`. Model-wide audit: `GET
.../get-requisition-raised-for-po-model-history/`.

---

## 5. Validations / guards

| Guard | Where | Rule |
|-------|-------|------|
| Requisition APPROVED | `raise_for_po` | only APPROVED requisitions can be raised |
| Company ownership | `raise_for_po` | requisition must belong to the user's company |
| Line ownership | `raise_for_po` / `update_raised_for_po` | every `line_item_id` must belong to the requisition |
| Duplicate line | `raise_for_po` | a line already in the active raise cannot be added again |
| One active raise | DB `unique_active_raise_per_requisition` | at most one non-cancelled raise per requisition |
| Editable/deletable state | `update`/`delete` | only `PENDING` |
| Non-empty selection | `update_raised_for_po` | a raise must keep ≥1 line item |

---

## 6. Cross-module integration

| Module | Direction | What flows |
|--------|-----------|------------|
| `requisition_management` | in | `Requisition` (must be APPROVED) + `RequisitionLineItem` selection; sets the `raised_for_purchase_order` flag |
| `procurement.quotation` | out | An RFQ can be floated from a raise (`raised_requisition_for_po` link); moves status to `RFQ` |
| `procurement.purchase_order` | out | `from_raised_po` PO creation consumes the raise (status → `PO_CREATED`); PO approval drives `PO_APPROVED` |
| `procurement.transaction_log` | out | every raise/update logs a `ProcurementTransactionLog` |

The **requisition quantity ceiling** is enforced downstream in the PO module (not here): a raise can
list lines, but `PurchaseOrderUtils._check_requisition_quantity_ceiling` prevents the sum of ordered
quantities across POs from exceeding the requisition's approved quantity. See the
[PO workflow §6](../purchase_order/purchase_order_workflow.md#6-validations--guards).

---

## 7. API surface

Mounted at `/api/procurement/purchase-order/raised-for-po/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `raised-for-po/fetch/` | list + statistics; filters: `company_id` (req), `status`, `requisition`, `date_from`, `date_to`, `search` |
| GET | `raised-for-po/{id}/detail/` | single record |
| POST | `raised-for-po/raise-for-po/` | raise / add lines → `201` |
| PUT/PATCH | `raised-for-po/{id}/update/` | edit PENDING (remarks + line selection) |
| DELETE | `raised-for-po/{id}/delete/` | delete PENDING |
| GET | `raised-for-po/{id}/status-history/` | status timeline + audit |
| GET | `raised-for-po/get-requisition-raised-for-po-model-history/` | model-wide audit |

### TypeScript contracts

```ts
export type RaisedForPOStatus = 'PENDING' | 'RFQ' | 'PO_CREATED' | 'PO_APPROVED' | 'CANCELLED'

export interface RaiseForPOInput {
  requisition_id: string
  raise_entire?: boolean          // default true
  line_item_ids?: string[]        // required when raise_entire === false
  remarks?: string
}

export interface RaiseForPOUpdateInput {
  remarks?: string
  line_item_ids?: string[]        // replaces the current selection; must be non-empty
}

export interface RaisedForPOStatistics {
  total_count: number
  status_breakdown: Record<RaisedForPOStatus, { label: string; count: number }>
}
```

---

## 8. What's NOT built yet / TODO (keep honest)

- **No explicit `cancel` endpoint.** `CANCELLED` is a valid status (and releases the unique
  constraint) but there is currently no action that sets it; cancellation happens implicitly when the
  linked PO/CS flow resolves. Treat manual cancellation as a gap.
- **`RFQ` status is set by the quotation module**, not this app — there is no raise-local "send to
  RFQ" action here.

---

### 🔧 Updating this doc
When you change the raise status set, the unique constraint, or an endpoint: update §3 (state machine)
and §7 (API), refresh **Last reviewed**, and keep §8 honest. The status tuple in
`purchase_order/models.py` is the source of truth.
