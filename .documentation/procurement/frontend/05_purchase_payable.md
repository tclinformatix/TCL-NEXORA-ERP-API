# 05 · Purchase Payable (AP Subledger) — Frontend Guide

> Backend reference: [`../purchase_payable/purchase_payable_workflow.md`](../purchase_payable/purchase_payable_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** 🗺️ **to build** — no page exists yet. Backend APIs are live.

---

## 1. Overview & where it fits

A **read-only subledger view** of what we owe suppliers. Records are **system-created** on GRN approval
— there is **no create/edit/transition UI**. This screen lets finance see outstanding/billed/paid
balances and drill into the requisition→PO→GRN→supplier chain. The companion **Accounting Config**
screen (Setup) is the only editable surface.

```mermaid
flowchart LR
    GRN[GRN approved] -->|auto| PAY[Payable OUTSTANDING]
    VB[Vendor Bill] -->|billed_amount| PAY
    PAYM[Payment] -->|settled_amount| PAY
    PAY -->|read-only views| UI[Purchase Payable screen]
```

**Placement:** Tier A (read-only) — add `Procurement Management → Purchase Payable`. Accounting Config:
Tier D (Setup).

---

## 2. Prerequisites

| Bucket | What must exist | Why |
|--------|-----------------|-----|
| Config | `ProcurementAccountingConfig` (one per company) | GRN approval can't accrue without it |
| Upstream | Approved GRNs | payables only exist after receipt |

---

## 3. What runs underneath

Nothing is triggered from this screen — it reads. Payable status moves are driven by GRN approval
(`OUTSTANDING`), Vendor Bill (`BILLED`), payment (`PARTIALLY_PAID`/`FULLY_PAID`), GRN reversal
(`REVERSED`). See backend §3.

---

## 4. Variable glossary

`grn`, `purchase_order`, `requisition`, `supplier`, `gross_amount`, `tax_amount`,
`landed_cost_amount`, `total_amount` (= gross + landed; **tax excluded**), `currency`/`exchange_rate`/
`total_amount_base`, `settled_amount`, `billed_amount`, `billed_landed_amount`, `status`, `ap_account`,
`ap_journal_entry`. **Lines:** `grn_line`, `po_line`, `item`, `accepted_quantity`, `unit_cost` (landed),
`gross_amount`, `vat_amount`, `ait_amount`, `landed_cost`, `line_total`.

Show `total_amount` (record currency) and `total_amount_base`; render a small progress bar for
`billed_amount / gross_amount` and `settled_amount / total_amount`.

---

## 5. Status machine & buttons

`OUTSTANDING → BILLED` and `OUTSTANDING → PARTIALLY_PAID → FULLY_PAID` (+ `REVERSED`). **No action
buttons** — view + drill-in only.

| Action | Any status |
|--------|:----------:|
| View detail / chain | ✅ |
| Edit / transition | — (system-driven) |

---

## 6. Screens to build

- **List:** company switcher + filters (status, supplier, PO, date); columns: payable no/GRN, supplier,
  total, billed %, settled %, status badge. Row → detail.
- **Detail:** header card (chain links to PO/GRN/supplier + amounts) + line table + the linked GL
  journal reference. All read-only.
- **Accounting Config (Setup screen):** form for `ProcurementAccountingConfig` (GR-IR clearing account,
  GRN/bill/debit-note journals, real AP, input VAT, AIT payable, PPV, landed-cost clearing, tolerance %).

---

## 7. API contracts

| Method | Path | Purpose |
|--------|------|---------|
| GET | `payable/fetch/` | list; `?company_id=` + filters |
| GET | `payable/{id}/detail/` | detail + lines + chain |
| GET | `accounting-config/get-config/` | company config |
| GET | `accounting-config/{id}/get-config-detail/` | detail |
| POST | `accounting-config/create-config/` | `ProcurementAccountingConfigInput` |
| PUT | `accounting-config/update-config/{pk}/` | update |
| GET | `accounting-config/get-procurement-accounting-config-history/` (+ model-history) | audit |

See [backend §6](../purchase_payable/purchase_payable_workflow.md#6-api-surface) for the config TS shape.

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor Finance
    Finance->>API: GET payable/fetch (read subledger)
    Finance->>API: GET payable/{id}/detail (drill chain)
    Note over Finance: status changes come from GRN/Bill/Payment, not this screen
```

---

## 9. Build notes & gotchas

1. **Read-only by design.** Do not add create/edit/transition controls — `is_system_created=True`.
2. **Config first.** Block GRN receiving UX (inventory) with a pre-flight that checks
   `accounting-config/get-config/` returns a config; without it, GRN approval fails server-side.
3. **`total_amount` excludes tax** (clearing basis). Don't reconcile it against the tax-inclusive Vendor
   Bill total — reconcile `billed_amount` vs `gross_amount` instead.
4. **Surface the GR-IR vs real-AP distinction** in tooltips so finance understands `default_ap_account`
   (clearing) ≠ `grni_ap_account` (real AP).
