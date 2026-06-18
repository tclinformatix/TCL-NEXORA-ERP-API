# Payment Management — Workflow

**Last reviewed:** 2026-06-15 · branch `farhan_accounting`
**Apps touched:** `accounting.payment_management`, `accounting.bank_management`, `procurement.purchase_payable`, `procurement.vendor_bill`, `accounting.subsidiary_ledger_management`, `accounting.cheque_management`, `system_manager.signatory_layer`, `supplier_management`.

> _As an AP clerk, I want to pay a supplier against their open bills — by EFT or cheque — through a
> **dynamic, multi-layer signatory approval**, so that the right amount leaves the right bank account, the
> payable is settled, the originating Vendor Bill / PO / Requisition stays traceable, and the GL stays balanced._

> **Frontend:** the AP screens live at `TCL HRM SITE/src/app/(admin)/accounting/payment-management/`
> (register + create/allocation modals + a `[paymentId]` detail route that embeds the shared
> `SignatoryCard` and a Requisition→PO→GRN→Bill source trace). Menu: **Accounting → Payments (AP)**.

---

## 1. Where it sits in Procure-to-Pay

```mermaid
flowchart LR
    GRN[GRN approved\nCr GR-IR Clearing] --> BILL[Vendor Bill posted\nCr real AP grni_ap_account]
    BILL --> PAY[Payment\nDr AP / Cr Bank]
    PAY --> SETTLE[PurchasePayableRecord\nsettled_amount += alloc\nstatus → PARTIALLY/FULLY_PAID]
```

The payment is the final P2P step: it **debits the real Accounts Payable** (`grni_ap_account`) the vendor
bill credited, and credits the bank (or the outstanding-cheques clearing account, if paid by cheque).

---

## 2. Data model

| Model | Key fields |
|---|---|
| **Payment** | `payment_no` (`{SHORT}-PAY-{YYMMDD}-{serial}`), `company`, `payment_type`, `supplier`, `payee_subsidiary_entity`, `bank_account`, `ap_account`, `payment_method`, `cheque`, `amount`/`fx_rate`, `withheld_ait`/`ait_account`, `payment_date`, `cost_center`, `status`, `bank_transaction`, `journal_entry`, `created_by`/`submitted_by`/`approved_by` |
| **PaymentAllocation** | `payment`, `purchase_payable` (FK → `procurement.PurchasePayableRecord`) or generic `target_*`, `allocated_amount` |
| **PaymentBatch / PaymentBatchItem** | batch disbursement grouping |
| **PaymentStatusHistory** | transition audit |

`payment_type` ∈ `VENDOR, EMPLOYEE, TAX, UTILITY, PROJECT, MISC`. `payment_method` ∈ `CHEQUE, EFT, CASH, RTGS, BEFTN, WIRE`.
Source: [`payment_management/models.py`](../../../accounting/payment_management/models.py).

---

## 3. State machine

`submit` initialises a **dynamic signatory approval chain** (see §3a). The `SUBMITTED → APPROVED`
hop is driven by the signatory engine, not a single approve call; a rejection at any layer reverts
the payment to **DRAFT** (correct + resubmit). `release/post/cancel/reverse` remain payment-service
transitions.

```
DRAFT ─submit─► SUBMITTED ═signatory layers═► APPROVED ─release─► RELEASED ─post─► POSTED ─reverse─► REVERSED
  │                 │                              │
  │                 └── reject (any layer) ──► DRAFT (resubmit)
  └── cancel ───────┴──────── cancel ───────────┘
```

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTED: submit (validate allocations + init signatory chain)
    SUBMITTED --> APPROVED: all signatory layers approve → PaymentApprovalUtils.post_approval_logic
    SUBMITTED --> DRAFT: any layer rejects → post_rejection_logic (resubmit)
    APPROVED --> RELEASED: release (issue cheque if CHEQUE)
    RELEASED --> POSTED: post (GL + AP settlement + bank cash leg)
    POSTED --> REVERSED: reverse (AP rollback + reversal entry)
    DRAFT --> CANCELLED: cancel
    SUBMITTED --> CANCELLED: cancel
    APPROVED --> CANCELLED: cancel
```

> **Maker-checker fallback:** if no `ERPSignatoryEngine` is configured for the company + Payment
> ContentType, `submit` skips chain creation and the legacy lightweight maker-checker applies
> (`PaymentService.approve/reject`, approver ≠ submitter). When a chain *does* exist, those service
> methods refuse and force the signatory flow.

---

## 3a. Dynamic signatory approval (mirrors Journal Entry / Requisition)

The approval step reuses the shared engine in `system_manager.signatory_layer` — the same one Journal
Entry, Requisition, PO, GRN and Vendor Bill use. No bespoke approval logic.

- **Init (`PaymentService.submit`)** → `ERPSignatoryApprovalUtils(request).create_approvals_for_task({signatory_engine_id, task_object_id, model_name:'Payment'})` (submitter = sequence 0 auto-approved, signatory layers = 1+). Resubmission resets the chain (`reset_all_approvals` + `notify_current_layer`).
- **Act** → the shared generic endpoints `/api/system-manager/signatory-layer-approval/{pk}/approve|reject/` (+ `override-approve|reject`). The frontend `SignatoryCard` consumes `signatory_details` / `signatory_history` returned by `PaymentDetailSerializer`.
- **Dispatch** → `model='payment'` is registered in `post_signatory_approval_business_logic` / `post_signatory_reject_business_logic` / `get_main_status` → `accounting/payment_management/utils/payment_approval_utils.py::PaymentApprovalUtils`:
  - `post_approval_logic` (all layers approved) → status **APPROVED**, sets `approved_by` = final approver, best-effort notification.
  - `post_rejection_logic` → status **DRAFT** (resubmittable), copies the rejection comment.

---

## 4. End-to-end sequence

```mermaid
sequenceDiagram
    participant Clerk as AP Clerk (maker)
    participant Sig as Signatory Layers
    participant Pay as PaymentService
    participant AP as APSettlementService
    participant GL as PostingEngine
    Clerk->>Pay: create (allocations to open payables)
    Clerk->>Pay: submit  → init signatory chain
    Sig->>Pay: approve each layer (generic signatory endpoints)
    Note over Sig,Pay: all layers approved → post_approval_logic → APPROVED
    Clerk->>Pay: release  (issues cheque if method=CHEQUE)
    Clerk->>Pay: post
    Pay->>GL: Dr AP / Cr Bank (+ Cr AIT) + POSTED BankTransaction (EFT)
    Pay->>AP: settled_amount += allocations → recompute PayableStatus → cascade VendorBill.payment_status
```

---

## 5. Posting matrix ([`payment_posting_service.py`](../../../accounting/payment_management/utils/payment_posting_service.py))

```
VENDOR (EFT):   Dr Accounts Payable (supplier-tagged)  gross
                    Cr Bank                              net cash (gross − withheld AIT)
                    Cr AIT Payable                       withheld AIT      [only if withholding]

VENDOR (CHEQUE): Dr Accounts Payable (supplier-tagged)  gross
                    Cr Outstanding-Cheques Clearing      net cash          ← bank moves later at clear
                    Cr AIT Payable                       withheld AIT

TAX/UTILITY/MISC: Dr <ap_account / expense>             Cr Bank
```

- AP account = `ProcurementAccountingConfig.grni_ap_account` (real AP) → fallback `TreasuryAccountingConfig.default_ap_control` → `payment.ap_account` override.
- Supplier is resolved/tagged via `ResolversAndValidators.resolve_subsidiary_entity`.
- EFT payments also create a POSTED cash-leg `BankTransaction (WITHDRAWAL)`. Cheque payments defer the cash
  leg to cheque clearing (see the [cheque doc](../cheque_management/cheque_two_stage_workflow.md)).

### Worked example — pay 10,000 with 500 AIT withheld (EFT)
```
Dr Accounts Payable 10,000
    Cr Bank          9,500
    Cr AIT Payable     500      →  bank book −9,500
```

---

## 6. AP settlement + Vendor Bill cascade ([`ap_settlement_service.py`](../../../accounting/payment_management/utils/ap_settlement_service.py))

On **post**: for each allocation's `purchase_payable`, `settled_amount += allocated_amount`, then
`PayableStatus` is recomputed: `BILLED → PARTIALLY_PAID → FULLY_PAID`. On **reverse**: `rollback_payment`
subtracts it back and re-derives the status. Integration is **service-layer only** — no procurement schema
changes, no reverse FKs.

**Vendor Bill cascade (`_sync_vendor_bills`):** after each payable is updated, every `VendorBill` that
reconciles it (`payable.vendor_bills` M2M) has its `payment_status` / `settled_amount` **derived** from
the aggregate settlement of *all* payables it covers — `OUTSTANDING → PARTIALLY_PAID → FULLY_PAID`. The
`PurchasePayableRecord` remains the authoritative settlement record; `VendorBill` is a derived mirror.
**PO / GRN / Requisition `status` are NOT mutated** (procurement-owned); PO payment progress is exposed
as a *derived rollup* in the trace serializer (`build_payable_trace(..., include_po_summary=True)`).

### Traceability (Requisition → PO → GRN → Vendor Bill → Payable)
`PaymentDetailSerializer` nests, per allocation, `payable_trace` = `{ supplier_name, requisition_no,
po_no, po_status, grn_no, vendor_bills[], total/settled/remaining, status, po_payment_rollup }`. The
chain walks `PaymentAllocation.purchase_payable → grn → purchase_order → requisition → Requisition`
(see [module integration map](../../module_integration/accounting_integration_map.md)).

---

## 7. Validations

| Rule | Enforced in |
|---|---|
| Σ allocations ≤ `amount` | `_validate_allocations` |
| Vendor payment requires a supplier + ≥1 payable allocation | `create_payment` |
| `allocated_amount ≤ (payable.total_amount − settled_amount)` | `APSettlementService.apply_payment` |
| Signatory chain drives SUBMITTED→APPROVED (maker-checker only as fallback) | `ERPSignatoryApproval` / `PaymentService.approve` guard |
| Approval complete before release; release before post | lifecycle |
| Net cash > 0 | posting service |
| Idempotent posting (unique `external_id = PAY:{id}`) | `JournalEntry.external_id` |

---

## 8. API ([`views/payment_viewset.py`](../../../accounting/payment_management/views/payment_viewset.py))

| Method | Path | Body |
|---|---|---|
| GET | `payment/fetch/?company=&status=&payment_type=&supplier=&bank_account=&date_from=&date_to=` (paginated) | — |
| GET | `payment/{id}/get/` → detail incl. `allocations[].payable_trace`, `signatory_details`, `signatory_history`, `bank_transaction_info`, `cheque_info` | — |
| GET | `payment/fetch-open-payables/?company=&supplier=` → each row carries the full source trace (supplier, requisition_no, po_no, grn_no, vendor_bills, remaining) | — |
| POST | `payment/create/` | `{payment_type, supplier?, bank_account, payment_method, cheque?, amount, withheld_ait?, ait_account?, payment_date, cost_center?, allocations:[{purchase_payable, allocated_amount}]}` |
| POST | `payment/{id}/submit/` → inits signatory chain · `release/` `post/` | — |
| POST | `payment/{id}/approve/` `reject/` | **maker-checker fallback only** — when a signatory chain exists, approve/reject via the generic `/system-manager/signatory-layer-approval/{pk}/approve|reject/` endpoints instead |
| POST | `payment/{id}/cancel/` | `{reason}` |
| POST | `payment/{id}/reverse/` | `{reversal_date, reason}` |

**Supplier master** (re-mounted 2026-06-15): `GET /api/supplier-management/supplier/dropdown/` → `[{id, supplier_name}]`
and `GET /api/supplier-management/supplier/fetch-suppliers/?company_id=&search=…`. Honours a `?company_id=`
override (falls back to the user's company). The AP create form uses the dropdown for the supplier picker.

---

## 9. Audit
Maker (`created_by`/`submitted_by`), final approver (`approved_by`), `PaymentStatusHistory`, the signatory
audit trail (`ERPSignatoryApproval` history / `signatory_history`), and the immutable `journal_entry` +
`bank_transaction` links. Reversal unwinds AP (and the Vendor Bill cascade) and posts a mirror entry.

## 10. What's NOT built yet
- **Payment batches** are modelled (`PaymentBatch`) but batch release/post endpoints are a later phase.
- **Employee/tax/utility** payees beyond a debit account + bank are minimal (no payroll/tax-return linkage).
- The signatory approval **inbox helpers** (`get_content_type_list_details` / `get_content_type_details`)
  are wired for Journal Entry but not yet for Payment — the per-document `SignatoryCard` on the payment
  detail page works fully; only the cross-document approval inbox summary is pending.
