# 06 · Vendor Bill (GRNI / Three-Way Match) — Frontend Guide

> Backend reference: [`../vendor_bill/vendor_bill_grni_workflow.md`](../vendor_bill/vendor_bill_grni_workflow.md)
> · costing: [`../costing_and_tax/costing_tax_framework.md`](../costing_and_tax/costing_tax_framework.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** 🗺️ **to build** — no page exists yet. Backend APIs are live.

---

## 1. Overview & where it fits

The supplier-invoice verification step that turns the GR-IR clearing accrual into **real Accounts
Payable**. The buyer picks billable GRNs of a PO/supplier, the system runs a **three-way match**
(PO ↔ GRN ↔ Invoice) per line, flags variances/exceptions, and on posting credits real AP + VAT − AIT,
reconciling the clearing account.

```mermaid
flowchart LR
    GRN[Billable GRNs] --> VB[Vendor Bill DRAFT]
    VB -->|match| M[3-way match: qty / price / tax]
    M -->|submit| PA[PENDING_APPROVAL] -->|signatory| POST[POSTED]
    POST -->|billed_amount ↑| PAY[Payable BILLED]
    POST -->|Dr clearing / Cr real AP + VAT − AIT| GL[Journal]
```

**Placement:** Tier A — add `Procurement Management → Vendor Bill`. Signatory approval document.

---

## 2. Prerequisites

| Bucket | What must exist | Surfaced as |
|--------|-----------------|-------------|
| Config | `ProcurementAccountingConfig`: `grni_ap_account`, `input_vat_account`, `ait_payable_account`, `vendor_bill_journal`, `purchase_price_variance_account`, `price_tolerance_percentage` | submit/post pre-flight |
| Upstream | Approved GRNs not yet fully billed (billable) | `billable-grns` picker |
| Config | Signatory engine row for Vendor Bill per company | submit |

---

## 3. What runs underneath

- `billable-grns` / `billable-landed-grns`: list receipts still owing an invoice (goods / freight).
- `create`: builds the bill from selected GRN lines; one bill can span multiple GRNs of the same
  PO/supplier.
- `match` (GET): the three-way match result — per line quantity (over-billing guard), unit price
  (variance vs PO), tax. Within `price_tolerance_percentage` → `VARIANCE` (posts to PPV); beyond →
  `EXCEPTION` (blocks submission).
- `submit-approval` → signatory → **post**: Dr GR-IR clearing / Cr real AP (+ input VAT, − AIT, ± PPV);
  updates payable `billed_amount` (→ BILLED) and PO `billed_quantity` (→ PARTIALLY/FULLY_BILLED).
- `reverse`: compensating entry.

---

## 4. Variable glossary

`bill_no`, `supplier`, `purchase_order`, linked `grns[]`, `invoice_no`/`invoice_date`,
`currency`/`exchange_rate`, `gross_amount`, `discount`, `vat_amount`, `ait_amount`,
`other_charges`, `net_payable` (= gross − discount + VAT − AIT + other), `status`/`status_display`,
`payment_status`/`settled_amount`, `signatory_details`/`signatory_history`, `bill_type`
(`STANDARD` / `FREIGHT`). **Match line:** `po_line`, `grn_line`, `billed_quantity`,
`po_unit_price`, `invoice_unit_price`, `price_variance`, `match_status` (`MATCHED`/`VARIANCE`/`EXCEPTION`).

---

## 5. Status machine & buttons

`DRAFT → PENDING_APPROVAL → POSTED` (+ `REJECTED`, `REVERSED`).

| Action | DRAFT | PENDING_APPROVAL | POSTED | REJECTED |
|--------|:-----:|:----------------:|:------:|:--------:|
| Edit / re-match | ✅ | — | — | ✅ |
| Submit | ✅ (no EXCEPTION lines) | — | — | ✅ |
| Reject | — | (signatory) | — | — |
| Reverse | — | — | ✅ | — |
| View / match / history | ✅ | ✅ | ✅ | ✅ |

Submit must be blocked while any match line is an `EXCEPTION`.

---

## 6. Screens to build

- **List:** filters (company/supplier/PO/status/date); columns: bill no, supplier, invoice no, net
  payable, status, payment status.
- **Create:** pick supplier/PO → select billable GRN lines → enter invoice no/date, prices, tax,
  discount, other charges → live three-way match preview.
- **Detail:** header card + match table (highlight VARIANCE amber / EXCEPTION red) + submit/reverse +
  `SignatoryCard` + history. Show the posted GL journal reference and linked payable.
- **Freight bill variant:** `bill_type=FREIGHT` against `billable-landed-grns` (clears landed-cost
  accrual; may be a different transporter supplier).

---

## 7. API contracts

Mounted at `/api/procurement/vendor-bill/`.

| Method | Path | Purpose |
|--------|------|---------|
| GET | `vendor-bill/fetch/` | list |
| GET | `vendor-bill/billable-grns/` | billable goods receipts |
| GET | `vendor-bill/billable-landed-grns/` | billable freight/landed receipts |
| GET | `vendor-bill/{id}/detail/` | detail |
| POST | `vendor-bill/create/` | create bill |
| PUT | `vendor-bill/{id}/update/` | edit DRAFT |
| GET | `vendor-bill/{id}/match/` | three-way match result |
| POST | `vendor-bill/{id}/submit-approval/` | → PENDING_APPROVAL |
| POST | `vendor-bill/{id}/reject/` | `{ rejection_reason }` |
| POST | `vendor-bill/{id}/reverse/` | `{ reversal_reason }` |

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor AP_Clerk
    AP_Clerk->>API: GET billable-grns (pick receipts)
    AP_Clerk->>API: create vendor bill + invoice details
    AP_Clerk->>API: GET {id}/match (review variances)
    AP_Clerk->>API: submit-approval (no EXCEPTION lines)
    Note over API: signatory → POSTED → Dr clearing / Cr real AP
```

---

## 9. Build notes & gotchas

1. **EXCEPTION blocks submit.** Re-fetch `match` after any edit; gate Submit on zero EXCEPTION lines and
   show each line's variance vs `price_tolerance_percentage`.
2. **Consolidation.** Support selecting lines from multiple GRNs (same PO/supplier) in one bill.
3. **Two clearing accounts.** Goods bills clear `default_ap_account` (GR-IR); FREIGHT bills clear
   `landed_cost_clearing_account`. Pick the right `billable-*` source per `bill_type`.
4. **Signatory document.** Render `SignatoryCard`; submit is async toward POSTED — re-fetch detail.
5. **Reverse is the only post-POSTED action** — surface it with a reason modal; payment status is
   derived from settlements (read-only here).
