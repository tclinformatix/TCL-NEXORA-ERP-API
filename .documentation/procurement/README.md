# Procurement Module — Complete Workflow Documentation

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** `procurement.*`, with hand-offs to `requisition_management`, `supplier_management`, `inventory_management`, `accounting`.

> **This README is the overview.** Each feature now has a deep per-feature workflow doc, and the
> frontend team has a dedicated build guide — see the indexes below.

### 📚 Per-feature backend docs
- [Requisition → Raised-for-PO](requisition_to_po/requisition_raised_for_po_workflow.md)
- [RFQ → Supplier Quotation → Comparative Statement](quotation/rfq_quotation_comparison_workflow.md)
- [Purchase Order](purchase_order/purchase_order_workflow.md)
- [Purchase Payable (AP subledger)](purchase_payable/purchase_payable_workflow.md)
- [Purchase Debit Note](purchase_debit_note/purchase_debit_note_workflow.md)
- [Vendor Bill / GRNI](vendor_bill/vendor_bill_grni_workflow.md) · [Costing & Tax](costing_and_tax/costing_tax_framework.md)
- [Terms & Conditions](terms_and_conditions/terms_and_conditions_workflow.md) · [Transaction Log](transaction_log/transaction_log_workflow.md)
- **[Cross-module integration map](module_integration/procurement_integration_map.md)** — the one-page wiring diagram

### 🖥️ Frontend build guide
- [Procurement Frontend Guide](frontend/README.md) — start with [`frontend/00_foundation.md`](frontend/00_foundation.md)

> _As a procurement officer, I want to turn an approved site requisement into a purchase
> order (optionally after comparing supplier quotations), receive the goods, and track
> what we owe each supplier — so that buying is controlled, auditable and costed correctly._

---

## 1. Module map

```
procurement/
├── models.py                       ← re-exports every sub-package model under the 'procurement' app label
├── urls.py                         ← mounts all sub-app routers
├── purchase_order/                 ← RequisitionRaisedForPO, PurchaseOrder, PurchaseOrderLineItems
├── quotation/                      ← RFQ, SupplierQuotation, SupplierQuotationComparison (CS), ComparisonLineAward
├── terms_and_conditions/           ← TermsandConditions (reusable PO terms)
├── purchase_payable/               ← ProcurementAccountingConfig, PurchasePayableRecord, PurchasePayableLineItem
├── purchase_debit_note/            ← ProcurementDebitNote, ProcurementDebitNoteLineItem  (QC returns / scrap)
├── vendor_bill/                    ← VendorBill, VendorBillLineItem  (GRNI / 3-way match → real AP)
└── transaction_log/                ← ProcurementTransactionLog (audit trail of procurement events)
```

> **Important registry note:** sub-packages such as `purchase_payable` and
> `purchase_debit_note` are **NOT** in `INSTALLED_APPS`. Their models are re-exported from
> [`procurement/models.py`](../../procurement/models.py) so Django registers them under the
> single `procurement` app label. That is why FK string refs are
> `'procurement.PurchasePayableRecord'`, `'procurement.ProcurementDebitNote'`, etc., and why
> their migrations live in `procurement/migrations/`.

---

## 2. What must be preloaded (configuration & master data)

Nothing in procurement works end-to-end until these exist for the operating **company**:

| Requirement | Where | Why |
|-------------|-------|-----|
| **CompanyModelSnapShot** | `snapshot` | every record is company-scoped (synced from HRM) |
| **EmployeeModelSnapshot** | `snapshot` | purchaser / created_by / approvers (synced from HRM) |
| **Currency** + **CompanyAccountingConfig.currency** (base currency) | `accounting` | PO currency + base-currency conversion |
| **Supplier** | `supplier_management` | who we buy from; tagged as a `SubsidiaryEntity` for AP subledger |
| **Item / ItemSubCategory / ItemCategory** | `inventory_management` | what we buy; **`ItemCategory.inventory_account` must be set** to approve a GRN |
| **UnitOfMeasure** | `inventory_management` | PO line units |
| **Warehouse** | `inventory_management.warehouse_management` | GRN destination |
| **TaxCode** master (per rate) | `accounting.tax_management` | VAT/AIT rate + GL routing; PO/bill lines reference these. See [costing & tax doc](costing_and_tax/costing_tax_framework.md) |
| **ProcurementAccountingConfig** (one per company) | `procurement.purchase_payable` | GRN: `default_ap_account` (now the **GR-IR clearing / dummy AP** control account), `default_grn_journal`. QC rejection: `debit_note_journal`, `purchase_returns_account`, `rejected_goods_loss_account`. **Vendor Bill**: `vendor_bill_journal`, `grni_ap_account` (real AP), `input_vat_account`, `ait_payable_account`, `purchase_price_variance_account`, `landed_cost_clearing_account`, `price_tolerance_percentage` |
| **FiscalYear / FiscalPeriod** (status `OPEN`) covering the posting date | `accounting` | GL journals refuse to post into a closed/absent period |
| **ERPSignatoryEngine** rows per document type per company | `system_manager.signatory_layer` | drives PO / GRN / QC / Debit-Note approvals |

> ⚠️ If the signatory engine row for a document type is missing, `submit_for_approval`
> raises `ERPSignatoryEngine.DoesNotExist`. Seeding these engines is **data setup**, not code.

---

## 3. End-to-end Procure-to-Pay flow

```mermaid
flowchart TD
    subgraph REQ[requisition_management]
      R1[Requisition APPROVED]
    end
    subgraph PROC[procurement]
      RPO[RequisitionRaisedForPO\nPENDING]
      RFQ[RFQ PUBLISHED]
      SQ[SupplierQuotation SUBMITTED]
      CS[Comparison CS APPROVED]
      PO[PurchaseOrder]
      PAY[PurchasePayableRecord]
      DN[ProcurementDebitNote]
    end
    subgraph INV[inventory_management]
      GRN[Goods Receipt Note]
      QC[QC Inspection]
    end

    R1 --> RPO
    RPO -->|Flow A: direct| PO
    RPO -->|Flow B: competitive| RFQ --> SQ --> CS --> PO
    PO -->|APPROVED / SENT_TO_VENDOR| GRN
    GRN -->|approval cascade| PAY
    GRN --> QC
    QC -->|reject| DN
    DN -->|posting reduces| PAY
```

There are two ways a PO is born:
- **Flow A — Direct PO**: an approved requisition is raised for PO and a PO is created directly.
- **Flow B — Competitive (RFQ → CS)**: an RFQ is floated, suppliers quote, quotations are
  compared (Comparative Statement), the CS is approved, and the winning award(s) generate a PO
  (`PurchaseOrder.source_rfq` is set).

---

## 4. Feature: Requisition → Raised-For-PO

`RequisitionRaisedForPO` is the bridge that "claims" an approved requisition (and selected
line items) into the procurement pipeline. A requisition can have **only one active
raise** (DB constraint `unique_active_raise_per_requisition`, excluding `CANCELLED`).

**State machine** (`RequisitionRaisedForPO.RAISED_FOR_PO_STATUS`):
```
PENDING ──► RFQ ──► PO_CREATED ──► PO_APPROVED
   └────────────────► PO_CREATED (direct, Flow A)
   └► CANCELLED (releases the requisition for a new raise)
```

Upstream requisition statuses (`requisition_management`): `DRAFT → SUBMITTED → APPROVED → RECIEVED` (or `REJECTED`). Only an **APPROVED** requisition may be raised for PO.

---

## 5. Feature: RFQ → Supplier Quotation → Comparative Statement (Flow B)

| Entity | Status enum | Transitions |
|--------|-------------|-------------|
| `RequestForQuotation` | `RFQStatus` | `DRAFT → PUBLISHED → CANCELLED` |
| `SupplierQuotation` | `SupplierQuotationStatus` | `PENDING → VIEWED → SUBMITTED` (`→ CANCELLED`) |
| `SupplierQuotationComparison` (CS) | `QuotationComparisonStatus` | `DRAFT → PENDING_APPROVAL → APPROVED` (`→ REJECTED / CANCELLED`) |

```mermaid
flowchart LR
    RFQ[RFQ DRAFT] --> PUB[PUBLISHED]
    PUB --> Q1[SupplierQuotation PENDING]
    Q1 --> Q2[VIEWED] --> Q3[SUBMITTED]
    Q3 --> CS[Comparison DRAFT]
    CS --> CSA[PENDING_APPROVAL]
    CSA -->|signatory| CSAP[APPROVED]
    CSAP --> AW[ComparisonLineAward → PO]
```

- An RFQ is built from raised-for-PO line items; suppliers submit `SupplierQuotation` +
  `SupplierQuotationLineItems` (unit prices, lead time, validity).
- The **Comparative Statement** (`SupplierQuotationComparison`) ranks quotations; each
  `ComparisonLineAward` records the winning supplier per line.
- CS approval (signatory) generates the PO(s) and stamps `PurchaseOrder.source_rfq`.

> **User story:** _As a buyer, I want to compare 3 supplier quotes side by side and have the
> approved winner flow straight into a PO, so I don't re-key prices and the award is auditable._

---

## 6. Feature: Purchase Order

The PO is the binding order to a supplier. It carries financials (subtotal, VAT, AIT,
discount, grand total), currency + exchange rate, delivery details, and line items
(`PurchaseOrderLineItems` with `ordered_quantity`, `unit_price`, `received_quantity`).

**State machine** (`PurchaseOrderStatusChoices`):
```
DRAFT ──► PENDING_APPROVAL ──► APPROVED ──► SENT_TO_VENDOR
  │              │                 │             │
  │              └► REJECTED        └────────────┴──► PARTIALLY_RECEIVED ──► FULLY_RECEIVED
  │                                                        │                      │
  └► CANCELLED                                             └► PARTIALLY_BILLED ──► FULLY_BILLED ──► CLOSED
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> PENDING_APPROVAL: submit (signatory)
    PENDING_APPROVAL --> APPROVED: all layers approve
    PENDING_APPROVAL --> REJECTED: any layer rejects
    APPROVED --> SENT_TO_VENDOR: dispatch
    APPROVED --> PARTIALLY_RECEIVED: GRN approved (partial)
    SENT_TO_VENDOR --> PARTIALLY_RECEIVED: GRN approved (partial)
    PARTIALLY_RECEIVED --> FULLY_RECEIVED: all qty received
    FULLY_RECEIVED --> FULLY_BILLED
    DRAFT --> CANCELLED
```

**Who moves `received_quantity` / PO status?** Not the PO module itself — the **GRN approval
cascade** does (see §7 and the GRN doc). `received_quantity` is incremented per PO line and
the PO flips to `PARTIALLY_RECEIVED` / `FULLY_RECEIVED` automatically.

**Key validations**
- Supplier required before approval (may be blank during RFQ phase).
- A GRN can only be created against a PO in `{APPROVED, SENT_TO_VENDOR, PARTIALLY_RECEIVED}`.
- GRN line received qty cannot push a PO line over its `ordered_quantity`.
- PO cannot be reversed-into once `FULLY_BILLED` / `CLOSED`.

---

## 7. Feature: Purchase Payable (Accounts Payable subledger)

When a **GRN is approved**, the system **auto-creates** a `PurchasePayableRecord`
(`is_system_created=True`, hidden from manual entry) plus per-line `PurchasePayableLineItem`s,
and posts the AP journal.

```
GRN APPROVED ──► PurchasePayableRecord (status OUTSTANDING)
                 + Journal: Dr Inventory (per ItemCategory) / Cr AP (supplier-tagged)
```

**State machine** (`PayableStatus`): `OUTSTANDING → PARTIALLY_PAID → FULLY_PAID` (`→ REVERSED`).

- `total_amount` = gross (qty × landed unit cost) + tax + landed costs, in base currency.
- **Basis is `received_quantity`** (receive-to-quarantine): the full received value is accrued
  as payable; QC rejections later **reduce** it via a Debit Note (§8).
- Reversing the GRN sets the payable to `REVERSED`.

**Config:** `ProcurementAccountingConfig` (one per company) supplies `default_ap_account` and
`default_grn_journal`. See [purchase_payable/models.py](../../procurement/purchase_payable/models.py).

---

## 8. Feature: Debit Note (supplier purchase return / scrap)

A `ProcurementDebitNote` is raised by the **QC Inspection** disposition when received goods
are rejected. It is the mechanism by which a rejection **reflects in accounting** (reduces AP)
and **in inventory** (withdraws quarantined stock). Full detail lives in the
[QC + Debit Note workflow doc](../inventory_management/quality_control/qc_and_debit_note_workflow.md);
the procurement-side summary:

**Reasons** (`DebitNoteReasonType`): `RETURN` (to vendor), `SCRAP` (write-off), `PRICE_ADJUSTMENT` (conditional accept).

**State machine** (`DebitNoteStatus`): `DRAFT → PENDING_APPROVAL → APPROVED → POSTED` (`→ REJECTED`).

```mermaid
flowchart TD
    QC[QC Inspection APPROVED\nreject lines] --> DN[Debit Note DRAFT\n system-created]
    DN --> SUB[submit-approval]
    SUB --> PA[PENDING_APPROVAL]
    PA -->|signatory approve| POST[Posting cascade]
    POST --> S1[Withdraw qty from QUARANTINE stock]
    POST --> S2[GL journal: RETURN/PRICE_ADJ → Dr AP / Cr Inventory; SCRAP → Dr Loss / Cr Inventory]
    POST --> S3[Reduce PurchasePayableRecord — except SCRAP]
    POST --> DONE[POSTED]
```

**Posting rules**
- `RETURN` / `PRICE_ADJUSTMENT`: `Dr AP / Cr Inventory`, **reduces** the linked payable.
- `SCRAP`: `Dr rejected_goods_loss_account / Cr Inventory`, payable **unchanged** (internal loss).
- Stock is only withdrawn from quarantine **on Debit Note posting**, keeping GL and the stock
  subledger atomic.

---

## 9. API surface (selected)

Mounted under `/api/procurement/` (see [`procurement/urls.py`](../../procurement/urls.py)).

| Area | Route prefix |
|------|--------------|
| Raised-for-PO | `purchase-order/raised-for-po/` |
| Purchase Orders | `purchase-order/purchase-orders/`, `purchase-order/line-items/` |
| RFQ / Quotations / CS | `rfq/rfqs/`, `rfq/supplier-quotations/`, `rfq/comparisons/` |
| Transaction log | `transaction-log/` |
| Purchase Payable | `payable/`, `accounting-config/` |
| Debit Note | `debit-note/` (`/fetch`, `/{id}/detail`, `/{id}/submit-approval`, `/{id}/reject`) |
| Vendor Bill / GRNI | `vendor-bill/` (`/fetch`, `/billable-grns`, `/create`, `/{id}/detail`, `/{id}/update`, `/{id}/match`, `/{id}/submit-approval`, `/{id}/reject`, `/{id}/reverse`) — see [`vendor_bill/vendor_bill_grni_workflow.md`](vendor_bill/vendor_bill_grni_workflow.md) |

Each lifecycle ViewSet follows the project convention: `viewsets.ViewSet` + `@action`
methods, a `utils`/`service` class taking `request`, and signatory-driven approvals.

---

## 10. Vendor Bill / GRNI — three-way match (built)

The supplier-invoice verification step that turns the GR-IR clearing accrual into a real
Accounts Payable liability. Full detail: [`vendor_bill/vendor_bill_grni_workflow.md`](vendor_bill/vendor_bill_grni_workflow.md).

- **Two-account / GR-IR model.** GRN approval now credits `default_ap_account` treated as a
  **GR-IR clearing / "dummy AP"** control account (no change to the GRN journal flow). The
  Vendor Bill **debits that clearing account and credits the real AP** (`grni_ap_account`),
  so the clearing balance nets to zero once every receipt is invoiced. Both AP-side lines are
  supplier-tagged via `SubsidiaryEntity`.
- **Three-way match.** PO ↔ GRN ↔ Invoice, per line: quantity (over-billing guard against
  received − already-billed), unit price (variance vs PO), and tax. A non-zero price variance
  within `price_tolerance_percentage` is a `VARIANCE` (posts to PPV); beyond tolerance it is an
  `EXCEPTION` that blocks submission.
- **Taxes.** Input VAT (Dr `input_vat_account`), AIT withholding (Cr `ait_payable_account`);
  net real AP = gross − discount + VAT − AIT + other charges.
- **Consolidation.** One bill can span multiple GRNs of the same PO/supplier; posting updates
  each `PurchasePayableRecord.billed_amount` (→ `BILLED`) and PO `billed_quantity`
  (→ `PARTIALLY_BILLED` / `FULLY_BILLED`).
- **Lifecycle:** `DRAFT → PENDING_APPROVAL → POSTED` (+ `REJECTED`, `REVERSED`), signatory-driven.
- **Taxes & freight:** VAT/AIT come from a `TaxCode` master and propagate PO → GRN/Payable →
  Bill with a `tax_summary` at each stage; freight is capitalised dynamically per item and
  cleared via a `FREIGHT` (transporter) bill against a landed-cost clearing account. Full
  detail: [`costing_and_tax/costing_tax_framework.md`](costing_and_tax/costing_tax_framework.md).

## 11. What's NOT built yet / TODO (keep honest)

- **Payments / settlement**: `PurchasePayableRecord.settled_amount` / `VendorBill.settled_amount`
  + `PARTIALLY_PAID/FULLY_PAID` exist but the payment-processing flow that updates them is out of scope.
- **Invoice discounts / other charges** beyond the line trade discount currently flow through
  the PPV plug rather than dedicated accounts; settlement (cash) discounts and PO advances are
  deferred to the payment flow.
- _(Done)_ **Landed-cost & freight clearing is built**: GRN approval splits the credit into a
  GR-IR (goods) accrual and a **landed-cost clearing** accrual, and that landed portion is now
  cleared by a `FREIGHT` Vendor Bill (same supplier or a separate transporter). See
  [`costing_and_tax/costing_tax_framework.md`](costing_and_tax/costing_tax_framework.md).
- **Debit Note creation is QC-driven only** (system-created); there is no manual debit-note entry UI.

---

### 🔧 Updating this doc
When you change a procurement status, validation, or endpoint: update the matching section's
**state machine + flowchart + validation list**, refresh the **`Last reviewed`** line, and keep
§11 honest. Status enums are the source of truth in each app's `models.py`; approval wiring is in
`system_manager/signatory_layer/erp_signatory_approval/utils.py`.
