# RFQ → Supplier Quotation → Comparative Statement — Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.quotation` (models), `procurement.rfq` (views/utils), with hand-offs to
`procurement.purchase_order`, `requisition_management`, `supplier_management`,
`accounting.tax_management`, `system_manager.signatory_layer`.

> _As a buyer, I want to float a Request for Quotation to several suppliers, collect their quotations,
> compare them side-by-side and award each line to the best bidder — so that the winning award flows
> straight into a Purchase Order without re-keying prices, and the whole competitive process is
> auditable._

This is **Flow B** of Procure-to-Pay (the competitive path). Flow A (direct PO) is documented in the
[Raised-for-PO doc](../requisition_to_po/requisition_raised_for_po_workflow.md).

---

## 1. Context & entities

```mermaid
flowchart LR
    RPO[RequisitionRaisedForPO] -->|raise-from-requisition| RFQ
    PO0[Existing PO] -->|raise-from-po| RFQ
    RFQ[RFQ DRAFT] -->|publish| PUB[RFQ PUBLISHED]
    PUB --> SQ[SupplierQuotation per supplier]
    SQ -->|submit| SQS[SupplierQuotation SUBMITTED]
    SQS --> CS[SupplierQuotationComparison DRAFT]
    CS -->|award each line| AW[ComparisonLineAward]
    AW -->|submit + approve| CSA[CS APPROVED]
    CSA -->|_generate_pos_from_cs| PO[PurchaseOrder per supplier]
```

| Entity | Model file | Purpose |
|--------|-----------|---------|
| `RequestForQuotation` (RFQ) | `procurement/quotation/models.py` | the quotation request; links to a raise (Flow 2) **or** an existing PO (Flow 3) |
| `RFQLineItem` | same | the items/quantities being quoted; can tag a requisition line or a PO line |
| `SupplierQuotation` | same | one supplier's response to an RFQ |
| `SupplierQuotationLineItems` | same | per-item price/lead-time/validity in a quotation |
| `SupplierQuotationComparison` (CS) | same | the comparative statement ranking quotations for an RFQ |
| `ComparisonLineAward` | same | the winning quotation line awarded per RFQ line |

**Views/utils:** `procurement/rfq/views/*.py` + `procurement/rfq/utils/*.py`. Router: `rfq/rfqs/`,
`rfq/rfq-line-items/`, `rfq/supplier-quotations/`, `rfq/supplier-quotation-line-items/`,
`rfq/comparisons/`, `reports/comparative-statement-export/`.

---

## 2. Data model highlights

### `RequestForQuotation`
| Field | Type | Notes |
|-------|------|-------|
| `rfq_no` | char(120) unique | auto-generated |
| `raised_requisition_for_po` | FK → `RequisitionRaisedForPO` (nullable) | **Flow 2** source |
| `po` | FK → `PurchaseOrder` (nullable) | **Flow 3** source (RFQ to re-source an existing PO) |
| `selected_suppliers` | M2M → `Supplier` | who is invited to quote |
| `deadline` | date | quotation deadline |
| `status` | `RFQStatus` | `DRAFT`/`PUBLISHED`/`CANCELLED` |

### `SupplierQuotationLineItems` — `recalculate_line_total()`
`base = unit_price × quantity`; `vat_amount = base × vat% / 100`; `ait_amount = base × ait% / 100`;
`line_total = base + vat − ait − discount` (all 3dp HALF_UP). These prices/percentages are what get
copied into the generated PO line.

### `ComparisonLineAward`
| Field | Notes |
|-------|-------|
| `comparison` | FK → CS |
| `rfq_line_item` | the line being awarded |
| `awarded_quotation_line` | FK → `SupplierQuotationLineItems` (nullable until awarded) |

Validation (`clean()`): the awarded line must correspond to the same RFQ line item **and** its
supplier quotation must be in the CS's `compared_quotations` set.

---

## 3. State machines

```
RFQ:               DRAFT ──publish──► PUBLISHED ──► CANCELLED
SupplierQuotation: PENDING ──mark-viewed──► VIEWED ──submit──► SUBMITTED   (──► CANCELLED)
Comparison (CS):   DRAFT ──submit──► PENDING_APPROVAL ──approve──► APPROVED
                     ▲                      │
                     └── re-draft ──────────┘ (and ──► REJECTED / CANCELLED)
```

```mermaid
stateDiagram-v2
    state RFQ {
      [*] --> DRAFT
      DRAFT --> PUBLISHED: publish
      DRAFT --> CANCELLED: cancel
      PUBLISHED --> CANCELLED: cancel
    }
    state Comparison {
      [*] --> CS_DRAFT
      CS_DRAFT --> PENDING_APPROVAL: submit (all lines awarded)
      PENDING_APPROVAL --> APPROVED: approve / post_approval_logic
      PENDING_APPROVAL --> REJECTED: reject / post_rejection_logic
      PENDING_APPROVAL --> CS_DRAFT: re-draft
      CS_DRAFT --> CANCELLED: cancel
    }
```

Enum sources: `RFQStatus`, `SupplierQuotationStatus`, `QuotationComparisonStatus`
(`procurement/quotation/models.py`).

---

## 4. Step-by-step workflow

### 4.1 Create the RFQ
- `POST rfq/rfqs/raise-from-requisition/` → from a `RequisitionRaisedForPO` (Flow 2). Moves the raise
  to status `RFQ`.
- `POST rfq/rfqs/raise-from-po/` → from an existing PO (Flow 3, re-sourcing).
- RFQ starts `DRAFT`. Add `RFQLineItem`s via `rfq/rfq-line-items/create/` (each may tag a requisition
  line or a PO line, validated by `clean()`).

### 4.2 Publish — `POST rfq/rfqs/{id}/publish/`
`DRAFT → PUBLISHED`. Suppliers in `selected_suppliers` become quotable. A CS can only be created
against a `PUBLISHED` RFQ (`create_comparison` guard: `rfq.status != PUBLISHED` → 400).

### 4.3 Supplier quotations
- `SupplierQuotation` rows are created per invited supplier (`PENDING`).
- `POST supplier-quotations/{id}/mark-viewed/` → `VIEWED`.
- Add/edit `SupplierQuotationLineItems` (price, VAT/AIT codes, lead time, validity).
- `POST supplier-quotations/{id}/submit/` → `SUBMITTED` (eligible for comparison).
- `POST supplier-quotations/{id}/update/` patches header taxes; `.../cancel/` → `CANCELLED`.

### 4.4 Build the comparison — `POST comparisons/create/`
`create_comparison`: validates the RFQ is `PUBLISHED`, snapshots the `compared_quotations` set, and
seeds one `ComparisonLineAward` per RFQ line (initially unawarded). `build_comparison_grid()` produces
the side-by-side grid (RFQ line × supplier price matrix) for the detail view.

### 4.5 Award lines
- `POST comparisons/{id}/award-line/` → set `awarded_quotation_line` for one RFQ line.
- `POST comparisons/{id}/award-all-to-supplier/` → award every line to a single supplier in one call.

### 4.6 Submit & approve
- `POST comparisons/{id}/submit/` → `DRAFT → PENDING_APPROVAL` (creates signatory approvals).
- Signatory layer calls `post_approval_logic` / `post_rejection_logic`. There are also direct
  `comparisons/{id}/approve/` and `.../reject/` actions (`approve_comparison`/`reject_comparison`).
- `POST comparisons/{id}/re-draft/` → `PENDING_APPROVAL → DRAFT` (to re-award).
- `POST comparisons/{id}/cancel/` → `CANCELLED`.

### 4.7 Award → PO generation (`_generate_pos_from_cs`)
On approval (after every line is awarded), POs are generated **grouped by winning supplier**:

- **Flow 2 (RFQ from a raise):** `_create_po_from_awards` builds a new `DRAFT` PO **per supplier
  group**. Each PO line copies the awarded quotation line's `unit_price`, VAT/AIT %, and discount;
  stamps `source_rfq` and `source_comparison_award`; resolves currency via `_resolve_default_currency`;
  defaults delivery date/address from the RFQ. The parent raise flips to `PO_CREATED`.
- **Flow 3 (RFQ from an existing PO):** the existing PO is assigned the winning supplier and stamped
  with `source_rfq`; `source_comparison_award` is linked onto its tagged PO lines. If the award is
  split across multiple suppliers, the first group updates the existing PO and additional groups
  create new POs.

`recalculate_po_totals(po)` runs on each generated PO. Each generation logs `PO_CREATED_FROM_CS` (or
`PO_SUPPLIER_ASSIGNED` for Flow 3) in the transaction log.

---

## 5. Validations / guards

| Guard | Where | Rule |
|-------|-------|------|
| RFQ must be PUBLISHED | `create_comparison` | a CS can't be built on a DRAFT/CANCELLED RFQ |
| One active CS per RFQ | `SupplierQuotationComparison.clean()` | no second DRAFT/PENDING_APPROVAL CS for the same RFQ |
| All lines awarded | `approve_comparison` + model `clean()` | every `ComparisonLineAward.awarded_quotation_line` must be set before APPROVED |
| Award integrity | `ComparisonLineAward.clean()` | awarded line must match the RFQ line and be in `compared_quotations` |
| Rejection reason | `reject_comparison` / model `clean()` | required when rejecting |
| Line-tag integrity | RFQ/SQ line `clean()` | requisition-line tags only when RFQ is requisition-sourced; PO-line tags only when PO-sourced |

---

## 6. Cross-module integration

| Module | Direction | What flows |
|--------|-----------|------------|
| `procurement.purchase_order` | out | CS approval generates/updates POs (`source_rfq`, `source_comparison_award`, copied prices) |
| `requisition_management` | in | RFQ lines can tag requisition lines (via the raise) |
| `supplier_management` | in | `selected_suppliers`; the awarded supplier becomes the PO's supplier |
| `accounting.tax_management` | in | quotation lines carry VAT/AIT codes that snapshot rates onto the generated PO lines |
| `procurement.transaction_log` | out | RAISED→RFQ, CS_APPROVED, PO_CREATED_FROM_CS, PO_SUPPLIER_ASSIGNED |
| `system_manager.signatory_layer` | both | CS `PENDING_APPROVAL → APPROVED/REJECTED` |

---

## 7. API surface

| Method | Path | Purpose |
|--------|------|---------|
| GET | `rfq/rfqs/fetch/` | list RFQs |
| GET | `rfq/rfqs/{id}/detail/` | RFQ detail + lines |
| POST | `rfq/rfqs/raise-from-requisition/` | create RFQ from a raise (Flow 2) |
| POST | `rfq/rfqs/raise-from-po/` | create RFQ from a PO (Flow 3) |
| POST | `rfq/rfqs/{id}/publish/` | DRAFT → PUBLISHED |
| POST | `rfq/rfqs/{id}/cancel/` | → CANCELLED |
| PUT/PATCH | `rfq/rfqs/{id}/update/` | edit DRAFT RFQ |
| GET | `rfq/rfqs/{id}/status-history/`, `.../get-rfq-history/`, `.../get-rfq-model-history/` | audit |
| * | `rfq/rfq-line-items/{fetch,create,{id}/update,{id}/delete}/` | RFQ line CRUD |
| GET | `rfq/supplier-quotations/fetch/`, `{id}/detail/` | quotations |
| POST | `rfq/supplier-quotations/{id}/{mark-viewed,submit,cancel}/`, PATCH `{id}/update/` | quotation lifecycle |
| * | `rfq/supplier-quotation-line-items/{fetch,create,{id}/update,{id}/delete}/` | quotation line CRUD |
| GET | `rfq/comparisons/fetch/`, `{id}/detail/` | CS list + grid |
| POST | `rfq/comparisons/create/` | build CS |
| POST | `rfq/comparisons/{id}/award-line/`, `.../award-all-to-supplier/` | awards |
| POST | `rfq/comparisons/{id}/{submit,approve,reject,re-draft,cancel}/` | CS lifecycle |
| GET | `rfq/comparisons/{id}/get-comparision-history/`, `.../get-comparision-model-history/` | audit |
| GET | `reports/comparative-statement-export/` | export the CS (report) |

### TypeScript contracts (selected)

```ts
export type RFQStatus = 'DRAFT' | 'PUBLISHED' | 'CANCELLED'
export type SupplierQuotationStatus = 'PENDING' | 'VIEWED' | 'SUBMITTED' | 'CANCELLED'
export type CSStatus = 'DRAFT' | 'PENDING_APPROVAL' | 'APPROVED' | 'REJECTED' | 'CANCELLED'

export interface AwardLineInput {
  rfq_line_item_id: string
  awarded_quotation_line_id: string
}
export interface AwardAllInput { supplier_id: string }
export interface RejectCSInput { rejection_reason: string }
```

---

## 8. What's NOT built yet / TODO (keep honest)

- **Flow 3 split-award** assigns the existing PO to the first supplier group and spins up new POs for
  the rest — review this heuristic if business wants a different default.
- **Currency on CS-generated POs** defaults to the company base currency (`_resolve_default_currency`)
  with `exchange_rate = 1`; multi-currency quotations are not yet reflected on the generated PO.
- **Supplier quotation entry is internal** (buyers key supplier prices); there is no supplier-facing
  portal for self-submission.

---

### 🔧 Updating this doc
When you change an RFQ/SQ/CS status, the award rules, or PO-generation grouping: update §3, §4.7, §5,
and §7, and refresh **Last reviewed**. Enums live in `procurement/quotation/models.py`; PO generation
in `procurement/rfq/utils/quotation_comparison_utils.py` (`_generate_pos_from_cs`,
`_create_po_from_awards`).
