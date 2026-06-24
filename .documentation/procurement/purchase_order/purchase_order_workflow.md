# Purchase Order — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.purchase_order`, with hand-offs to `requisition_management`,
`procurement.quotation` (RFQ/CS), `supplier_management`, `inventory_management` (GRN),
`procurement.vendor_bill`, `procurement.purchase_payable`, `accounting`, `system_manager.signatory_layer`.

> _As a procurement buyer, I want to translate an approved requisition (or an approved comparative
> statement) into a binding purchase order to a supplier — with quantities, prices, currency, taxes
> and delivery terms — so that goods can be received, the order can be tracked to fulfilment, and the
> invoice can be three-way matched against the order and the receipt._

---

## 1. Context

The Purchase Order (PO) is the authoritative buying document. It is the hinge of the
Procure-to-Pay (P2P) flow: everything before it (requisition, RFQ, comparative statement) exists to
**produce** a PO, and everything after it (GRN, payable, vendor bill, debit note) **consumes** it.

```mermaid
flowchart LR
    subgraph Upstream
      RPO[RequisitionRaisedForPO]
      CS[Comparison APPROVED]
    end
    PO[PurchaseOrder]
    subgraph Downstream
      GRN[GRN approval]
      VB[Vendor Bill]
      PAY[PurchasePayableRecord]
    end
    RPO -->|Flow A / from_requisition| PO
    CS -->|Flow B / source_rfq| PO
    PO -->|received_quantity ↑| GRN
    GRN --> PAY
    PO -->|billed_quantity ↑| VB
```

**Source files**
| Concern | File |
|---------|------|
| Models | [`procurement/purchase_order/models.py`](../../../procurement/purchase_order/models.py) |
| ViewSet (endpoints) | [`procurement/purchase_order/views/purchase_order_views.py`](../../../procurement/purchase_order/views/purchase_order_views.py) |
| Business logic | [`procurement/purchase_order/utils/purchase_order_utils.py`](../../../procurement/purchase_order/utils/purchase_order_utils.py) |
| Line-item views/utils | `purchase_order/views/purchase_order_line_item_views.py`, `purchase_order/utils/purchase_order_line_item_utils.py` |
| Serializers | `purchase_order/serializers/purchase_order_serializers.py` |
| Router mount | [`procurement/urls.py`](../../../procurement/urls.py) → `purchase-order/purchase-orders/`, `purchase-order/line-items/` |

---

## 2. Data model

### `PurchaseOrder` (`purchase_order/models.py`)

| Field | Type | Notes |
|-------|------|-------|
| `id` | UUID PK | non-editable |
| `po_no` | char(50) unique | auto `{COMPANY_SHORT}-PO-{YYMMDD}-{serial}`; serial is company-scoped and **monotonic across dates** (see `_generate_po_no`) |
| `requisition` | FK → `RequisitionRaisedForPO` (PROTECT, nullable) | set for Flow A (`from_raised_po` / `from_requisition`) |
| `source_rfq` | FK → `procurement.RequestForQuotation` (PROTECT, nullable) | set for Flow B (CS-generated). String ref avoids circular import |
| `supplier` | FK → `Supplier` (PROTECT, nullable) | **nullable** so a Flow-B PO can exist before a supplier is awarded; **required before approval** (`clean()`) |
| `terms_and_conditions` | FK → `TermsandConditions` (PROTECT, nullable) | reusable template |
| `terms_and_conditions_text` | text | **snapshot** of the T&C body at PO time (defaults from the template if omitted) |
| `purchaser` | FK → `EmployeeModelSnapshot` (PROTECT) | drives company resolution for PO-no + notifications |
| `purchase_currency` | FK → `Currency` (PROTECT) | the currency prices are entered in |
| `exchange_rate` | decimal(18,6) default 1 | purchase→base conversion |
| `exchange_currency` | FK → `Currency` (PROTECT) | the base/local currency |
| `subtotal` | decimal(18,3) | Σ line bases (`unit_price × ordered_quantity`) |
| `value_added_tax_percentage` / `_amount` | decimal | header-level VAT snapshot/total |
| `advance_income_tax_percentage` / `_amount` | decimal | header-level AIT (withholding) snapshot/total |
| `discount_amount` | decimal(18,3) | Σ line discounts |
| `others_additional_particulars` (+ `_amount`) | char / decimal | freeform extra charge; amount required if label set |
| `grand_total` | decimal(18,3) | `subtotal + VAT − AIT − discount + others` |
| `status` | char(30) `PurchaseOrderStatusChoices` | see §3, default `DRAFT` |
| `expected_delivery_date` | date (required) | |
| `delivery_address` | text (required) | |
| `delivery_contact_person` (+ `_contact_no`) | FK Employee / char | optional |
| `po_creation_mode` | char(100) | `'direct'` \| `'from_raised_po'` \| `'from_requisition'` — used by the list filter |
| `created_by` / `last_updated_by` / `approved_by` (+ timestamps) | FK Employee | audit |

### `PurchaseOrderLineItems` (`purchase_order/models.py`)

| Field | Type | Notes |
|-------|------|-------|
| `purchase_order` | FK → PO (CASCADE) | parent; `unique_together (purchase_order, line_no)` |
| `line_no` | positive int | auto-assigned 1..N at create |
| `tagged_requisition_line` | FK → `RequisitionLineItem` (SET_NULL) | back-reference for requisition-ceiling checks |
| `source_comparison_award` | FK → `procurement.ComparisonLineAward` (PROTECT) | set only for CS-generated PO lines (traceability) |
| `item` | FK → `Item` (PROTECT) | what is being bought |
| `ordered_quantity` | decimal(18,3) | |
| `order_unit` | FK → `UnitOfMeasure` (PROTECT) | |
| `unit_price` | decimal(18,3) | in PO currency |
| `vat_tax_code` / `ait_tax_code` | FK → `tax_management.TaxCode` (PROTECT, nullable) | **master source of rate + GL routing**; rate snapshots onto the `_percentage` fields |
| `value_added_tax_percentage` / `_amount`, `advance_income_tax_percentage` / `_amount`, `discount_amount` | decimal | snapshots/computed |
| `line_total` | decimal(18,3) | `base + VAT − AIT − discount` |
| `received_quantity` | decimal(18,3) | **incremented by GRN approval — not user-editable** |
| `billed_quantity` | decimal(18,3) | **incremented by Vendor Bill posting — not user-editable** |

> **Tax codes are the master.** `recalculate_po_totals()` re-reads `vat_tax_code.rate` /
> `ait_tax_code.rate` and snapshots them onto the line's `_percentage` columns, so historical PO
> amounts never drift if a tax code's rate later changes. A manual percentage override is honoured
> only when no tax code is set.

---

## 3. State machine

`PurchaseOrderStatusChoices` (`purchase_order/models.py:84`):

```
DRAFT ──submit──► PENDING_APPROVAL ──(all signatory layers)──► APPROVED ──dispatch*──► SENT_TO_VENDOR
  │  ▲                  │                                          │                         │
  │  └──REJECTED◄───────┘ (any layer rejects; editable+resubmit)  └──── GRN approval ───────┘
  │                                                                         │
  └──CANCELLED                                          PARTIALLY_RECEIVED ──► FULLY_RECEIVED
                                                                 │                  │
                                                  Vendor Bill posting ──► PARTIALLY_BILLED ──► FULLY_BILLED ──► CLOSED
```
\* `SENT_TO_VENDOR` is a defined enum value; dispatch is currently a forward state used by downstream
receiving — see §10 TODO for the dispatch action gap.

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> PENDING_APPROVAL: submit_po (signatory created)
    REJECTED --> PENDING_APPROVAL: submit_po (resubmit, approvals reset)
    PENDING_APPROVAL --> APPROVED: post_approval_logic (final layer)
    PENDING_APPROVAL --> REJECTED: post_rejection_logic (any layer)
    APPROVED --> PARTIALLY_RECEIVED: GRN approved (partial)
    APPROVED --> FULLY_RECEIVED: GRN approved (full)
    SENT_TO_VENDOR --> PARTIALLY_RECEIVED: GRN approved (partial)
    PARTIALLY_RECEIVED --> FULLY_RECEIVED: all qty received
    FULLY_RECEIVED --> PARTIALLY_BILLED: Vendor Bill posted (partial)
    PARTIALLY_BILLED --> FULLY_BILLED: Vendor Bill posted (full)
    FULLY_BILLED --> CLOSED
    DRAFT --> CANCELLED: cancel_po
    APPROVED --> CANCELLED: cancel_po
```

**Who moves which status?**
- `DRAFT → PENDING_APPROVAL` and `REJECTED → PENDING_APPROVAL`: `PurchaseOrderUtils.submit_po`.
- `PENDING_APPROVAL → APPROVED / REJECTED`: the **signatory engine** calls
  `PurchaseOrderUtils.post_approval_logic` / `post_rejection_logic` (static hooks).
- `→ PARTIALLY_RECEIVED / FULLY_RECEIVED` and `received_quantity`: the **GRN approval cascade**
  (`inventory_management`), **not** the PO module. See the
  [GRN workflow](../../inventory_management/good_reciept_note/GRN_workflow.md).
- `→ PARTIALLY_BILLED / FULLY_BILLED` and `billed_quantity`: **Vendor Bill posting**. See the
  [Vendor Bill workflow](../vendor_bill/vendor_bill_grni_workflow.md).
- `→ CANCELLED`: `PurchaseOrderUtils.cancel_po`.

---

## 4. Step-by-step workflow

### 4.1 Create — `POST purchase-order/purchase-orders/create/`
`PurchaseOrderViewSet.create_po → PurchaseOrderUtils.create_po(payload)` (`@transaction.atomic`).

`po_creation_type` selects the source path:

| `po_creation_type` | Behaviour |
|--------------------|-----------|
| `direct` | free-form lines; `items` + `uom` come from the utils endpoint; no requisition tagging |
| `from_raised_po` | requires `raised_for_po_id` (status must be `PENDING` or `RFQ`); each line's `tagged_requisition_line_id` **must belong** to that raise; on success the raise flips to `PO_CREATED` |
| `from_requisition` | each line requires `tagged_requisition_line_id` |

Steps inside `create_po`:
1. `SystemManager._check_user_company_permission(...)` — company scoping guard.
2. Resolve `employee` (`_get_employee_snapshot`).
3. Validate creation-type prerequisites + `supplier_id`, ≥1 line item, currency ids, delivery date.
4. Resolve/snapshot T&C text from the template if `terms_and_conditions_text` omitted.
5. Build & `save()` the `PurchaseOrder` header (this triggers `_generate_po_no` + `full_clean`).
6. Create each `PurchaseOrderLineItems` (line_no enumerated from 1), validating requisition tags.
7. `recalculate_po_totals(po)` — recomputes line VAT/AIT/line_total + header roll-ups via `.update()`.
8. If `from_raised_po`, set the raise to `PO_CREATED`.
9. `AuditLogMixin().log_action(action='CREATE')` + `TransactionLogUtils.log(PO_CREATED_DIRECT)`.
10. Return `201 { message, data: PODetail }`.

### 4.2 Update — `PUT/PATCH purchase-order/purchase-orders/{id}/update/`
`update_po`: only `DRAFT` or `REJECTED` POs are editable. Whitelisted header fields only
(`updatable` list); line edits go through the line-item endpoints. No totals recompute here unless
lines change.

### 4.3 Line items — `purchase-order/line-items/`
`PurchaseOrderLineItemViewSet` + `purchase_order_line_item_utils.py`. Every create/update/delete
calls `recalculate_po_totals(po)` so header financials stay consistent.

### 4.4 Submit — `POST purchase-order/purchase-orders/{id}/submit/`
`submit_po`. Pre-checks (see §6). On success:
- status → `PENDING_APPROVAL`;
- creates signatory approvals via `ERPSignatoryEngine` / `ERPSignatoryApproval.create_approvals_for_task`
  (or `reset_all_approvals` + `notify_current_layer` on resubmit);
- logs `PO_SUBMITTED`.

### 4.5 Approve / Reject (signatory-driven)
The signatory layer invokes the static hooks:
- `post_approval_logic(task_object_id)` — re-runs the requisition-ceiling guard (race defence),
  sets `APPROVED` + `approved_at`/`approved_by`, flips the parent raise to `PO_APPROVED` **once all
  its POs are APPROVED/CANCELLED**, logs `PO_APPROVED`, notifies the purchaser.
- `post_rejection_logic(task_object_id)` — sets `REJECTED`, logs `PO_REJECTED`, notifies. A rejected
  PO is editable and can be resubmitted (approvals reset).
- `get_main_status(task_object_id)` — returns the lowercased status for the signatory widget.

### 4.6 Assign supplier (Flow B) — `POST .../{id}/assign-supplier/`
`assign_supplier_to_po`: only when status is `PENDING_APPROVAL`, `supplier` is null, and `source_rfq`
is set. Status stays `PENDING_APPROVAL`. Logs `PO_SUPPLIER_ASSIGNED`.

### 4.7 Cancel — `POST .../{id}/cancel/`
`cancel_po`: blocked in received/billed/closed/already-cancelled states **and** when the source RFQ
has an active CS (`DRAFT`/`PENDING_APPROVAL`). Logs `PO_CANCELLED`.

### 4.8 History
- `GET .../{id}/status-history/` → `get_po_status_history`: merges `CRUDLog` + `ProcurementTransactionLog`.
- `GET .../{id}/get-po-history/` → `get_po_history`: rich field-level diff (`CRUDLog.for_object`).
- `GET .../get-po-model-history/` → model-wide audit (`audit.utils.get_model_class_history`).

---

## 5. Financial computation (`recalculate_po_totals`)

For each line: `base = unit_price × ordered_quantity` (3dp, HALF_UP);
`vat_amount = base × vat_pct / 100`; `ait_amount = base × ait_pct / 100`;
`line_total = base + vat − ait − discount`. Header: `subtotal = Σ base`, `grand_total = subtotal +
Σvat − Σait − Σdiscount + others_additional_particulars_amount`. Writes use queryset `.update()` to
avoid `save()` recursion, then mirrors values onto the in-memory instance for the caller.

---

## 6. Validations / guards

| Guard | Where | Rule |
|-------|-------|------|
| Supplier before approval | `PurchaseOrder.clean()` | `supplier` required at `PENDING_APPROVAL`; direct (non-RFQ) POs always require a supplier |
| Creation-type integrity | `create_po` | `from_raised_po` raise must be `PENDING`/`RFQ`; tagged lines must belong to the raise |
| Editable states | `update_po` / `submit_po` | only `DRAFT` / `REJECTED` |
| ≥1 line item | `submit_po` | cannot submit an empty PO |
| **Requisition quantity ceiling** | `_check_requisition_quantity_ceiling` | Σ `ordered_quantity` across all *committed* POs for a requisition line cannot exceed `requisition_quantity`. Checked at submit (`include_self=False`) **and** again at approval (`include_self=True`, race defence) |
| Cancel guard | `cancel_po` | not in received/billed/closed/cancelled; no active CS on source RFQ |

*Committed PO statuses* = `{PENDING_APPROVAL, APPROVED, SENT_TO_VENDOR, PARTIALLY_RECEIVED, FULLY_RECEIVED, PARTIALLY_BILLED, FULLY_BILLED}` (`_COMMITTED_PO_STATUSES`).

---

## 7. Cross-module integration

| Module | Direction | What flows |
|--------|-----------|------------|
| `requisition_management` | in | Approved requisition + lines → PO via `RequisitionRaisedForPO`; ceiling enforced against `RequisitionLineItem.requisition_quantity` |
| `procurement.quotation` | in | CS approval generates PO(s), stamps `source_rfq` and `source_comparison_award` per line |
| `supplier_management` | in | `Supplier` (also a `SubsidiaryEntity` for the AP subledger) |
| `inventory_management` (GRN) | out | GRN approval increments `received_quantity` and flips PO to `PARTIALLY/FULLY_RECEIVED` |
| `procurement.vendor_bill` | out | Vendor Bill posting increments `billed_quantity` and flips PO to `PARTIALLY/FULLY_BILLED` |
| `procurement.purchase_payable` | out (indirect) | GRN accrual creates the payable keyed off PO + supplier |
| `accounting` | config | `Currency`, base-currency via `CompanyAccountingConfig`; PO itself posts **no GL** (GL happens at GRN/Bill) |
| `system_manager.signatory_layer` | both | drives `PENDING_APPROVAL → APPROVED/REJECTED` |

> The PO module **does not post journals**. GL impact begins at GRN approval (accrual) and is
> finalised by the Vendor Bill (real AP). See the
> [integration map](../module_integration/procurement_integration_map.md).

---

## 8. API surface

Mounted at `/api/procurement/purchase-order/purchase-orders/` (+ `.../line-items/`).

| Method | Path | Purpose |
|--------|------|---------|
| GET | `purchase-order/purchase-orders/fetch/` | list; filters: `company_id` (req), `status`, `supplier`, `rfq`, `raised_for_po`, `date_from`, `date_to`, `search`, `po_creation_type` |
| GET | `purchase-order/purchase-orders/{id}/detail/` | full detail `{ data }` |
| POST | `purchase-order/purchase-orders/create/` | create → `201 { message, data }` |
| PUT/PATCH | `purchase-order/purchase-orders/{id}/update/` | DRAFT/REJECTED header edit |
| POST | `purchase-order/purchase-orders/{id}/submit/` | → PENDING_APPROVAL |
| POST | `purchase-order/purchase-orders/{id}/assign-supplier/` | Flow-B supplier assignment |
| POST | `purchase-order/purchase-orders/{id}/cancel/` | → CANCELLED |
| GET | `purchase-order/purchase-orders/{id}/status-history/` | CRUDLog + TransactionLog |
| GET | `purchase-order/purchase-orders/{id}/get-po-history/` | rich field-level audit |
| GET | `purchase-order/purchase-orders/get-po-model-history/` | model-wide audit |
| GET | `utils/po/utils/` (utility viewset) | lookups: companies, suppliers, employees, currencies, terms, raised-for-po, items, uom, status enum, `po_creation_type` |

> **Note:** approval/rejection are **not** dedicated PO endpoints — they are driven through the
> signatory-layer approval API, which calls `post_approval_logic` / `post_rejection_logic`.

### TypeScript contracts

```ts
export type POStatus =
  | 'DRAFT' | 'PENDING_APPROVAL' | 'REJECTED' | 'APPROVED' | 'SENT_TO_VENDOR'
  | 'PARTIALLY_RECEIVED' | 'FULLY_RECEIVED' | 'PARTIALLY_BILLED' | 'FULLY_BILLED'
  | 'CANCELLED' | 'CLOSED'

export type POCreationType = 'direct' | 'from_raised_po' | 'from_requisition'

export interface POCreate {
  po_creation_type: POCreationType
  raised_for_po_id?: string          // required when from_raised_po
  supplier_id: string
  purchase_currency_id: string
  exchange_currency_id: string
  exchange_rate?: string             // default '1'
  value_added_tax_percentage?: number
  advance_income_tax_percentage?: number
  discount_amount?: number
  others_additional_particulars?: string
  others_additional_particulars_amount?: number   // required if label set
  expected_delivery_date: string     // YYYY-MM-DD
  delivery_address: string
  delivery_contact_person?: string   // employee_id
  delivery_contact_person_contact_no?: string
  terms_and_conditions_id?: string
  terms_and_conditions_text?: string // defaults from template
  remarks?: string
  line_items: POLineInput[]
}

export interface POLineInput {
  item_id: string
  order_unit_id: string
  ordered_quantity: number
  unit_price: number
  value_added_tax_percentage?: number
  advance_income_tax_percentage?: number
  discount_amount?: number
  description?: string
  tagged_requisition_line_id?: string  // required for from_raised_po / from_requisition
}

export interface AssignSupplierInput { supplier_id: string }
```

---

## 9. Accounting / side-effects summary

The PO carries financial intent but **posts nothing to the GL**. The first GL event is the GRN
accrual (Dr Inventory / Cr GR-IR clearing), and the Vendor Bill converts clearing → real AP. The PO's
`received_quantity` / `billed_quantity` are the cumulative counters those downstream documents drive,
and they are what flip the PO through its received/billed states. See
[purchase_payable](../purchase_payable/purchase_payable_workflow.md) and
[vendor_bill](../vendor_bill/vendor_bill_grni_workflow.md).

---

## 10. What's NOT built yet / TODO (keep honest)

- **No dedicated `dispatch` action.** `SENT_TO_VENDOR` exists as an enum and is honoured by GRN
  creation, but there is no PO endpoint that performs the `APPROVED → SENT_TO_VENDOR` transition.
- **`CLOSED` is terminal but not auto-set** by any current code path; it is a manual/end-state placeholder.
- **RFQ lookup in the utils endpoint is a stub** (`informations['rfq'] = []  # TODO`).
- Approve/reject have no REST endpoints of their own (signatory-driven only) — the frontend must use
  the signatory approval API, not a PO-local button that POSTs to the PO router.

---

### 🔧 Updating this doc
When you change a PO status, validation, or endpoint: update §3 (state machine + mermaid), §6
(validations), §8 (API + TS), refresh the **Last reviewed** line, and keep §10 honest. The status
enum in `purchase_order/models.py` is the source of truth; approval wiring lives in
`system_manager/signatory_layer/erp_signatory_approval/utils.py`.
