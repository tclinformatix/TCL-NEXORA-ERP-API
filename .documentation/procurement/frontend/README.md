# Procurement — Frontend Implementation Guide

**Audience:** the frontend team building/maintaining procurement screens in the Next.js **TCL HRM SITE** app.
**Last reviewed:** 2026-06-23 · branch `farhan_project_management`

> This guide tells you **what to build and exactly how to wire it to the API** — feature by feature —
> and **audits the pages that already exist** for gaps and anomalies. It is the frontend companion to
> the backend workflow docs in [`../`](../README.md). Where this guide says _"what happens
> underneath"_, the backend docs explain the server cascade in depth.

---

## 0. How to read this guide

1. **Read [`00_foundation.md`](00_foundation.md) first.** It defines everything shared across
   procurement screens: the `/api/procurement/` client pattern, auth + company scoping, pagination,
   the response envelope, permissions, the **document lifecycle + button-visibility matrix**, the
   signatory widget (`SignatoryCard`), multi-currency line maths, and the reusable HRM components.
2. **Then open the feature doc** you're implementing. Every feature doc has the **same sections** and,
   for already-built features, an **"Existing implementation & anomaly audit"** section citing exact
   files/lines and recommended fixes.
3. **Mind the placement tiers** (§3). Not every backend feature is a left-nav item — some are
   read-only views, some are reached only from a parent (Debit Note from QC).

---

## 1. Feature catalogue

| # | Doc | What the user does | Status in HRM site |
|---|-----|--------------------|--------------------|
| — | [`00_foundation.md`](00_foundation.md) | **Read first** — conventions, lifecycle, components | — |
| 01 | [`01_raised_requisition_for_po.md`](01_raised_requisition_for_po.md) | Claim an approved requisition (or lines) into procurement | ✅ built |
| 02 | [`02_rfq_and_supplier_quotation.md`](02_rfq_and_supplier_quotation.md) | Float RFQs, capture supplier quotations | ✅ built |
| 03 | [`03_comparative_statement.md`](03_comparative_statement.md) | Compare quotes, award per line, approve → PO | ✅ built |
| 04 | [`04_purchase_order.md`](04_purchase_order.md) | Create/submit/track POs + line items | ✅ built |
| 05 | [`05_purchase_payable.md`](05_purchase_payable.md) | Read-only AP subledger + accounting config | 🗺️ to build |
| 06 | [`06_vendor_bill.md`](06_vendor_bill.md) | Three-way match GRNI bills → real AP | 🗺️ to build |
| 07 | [`07_terms_and_conditions.md`](07_terms_and_conditions.md) | Reusable PO T&C master | 🗺️ to build (consumed by PO form today) |

> **Debit Note** has no procurement-side screen — it is raised from a QC disposition. Document/build it
> from the QC flow: see [inventory FE doc 04](../../inventory_management/frontend/04_quality_control_and_debit_note.md)
> and the [backend Debit Note doc](../purchase_debit_note/purchase_debit_note_workflow.md).

---

## 2. The procurement frontend surface, at a glance

```mermaid
flowchart TD
    subgraph Pipeline["Procure-to-Pay (operational)"]
      RPO[01 Raised Requisition] --> RFQ[02 RFQ + Quotation]
      RFQ --> CS[03 Comparative Statement]
      CS --> PO[04 Purchase Order]
      RPO -.direct.-> PO
    end
    subgraph Downstream["Receiving & Finance"]
      GRN[GRN - inventory module]
      VB[06 Vendor Bill]
      PAY[05 Purchase Payable - read only]
    end
    subgraph Setup["Setup"]
      TC[07 Terms & Conditions]
    end
    PO --> GRN --> PAY
    PO --> VB --> PAY
    TC -.feeds.-> PO
```

**Build/repair order:** 04 PO fixes → 01/02/03 polish → 07 Terms master → 06 Vendor Bill (new) →
05 Payable views (new).

---

## 3. Navigation & placement tiers

Reuse the inventory tier model
([inventory FE foundation §12](../../inventory_management/frontend/00_foundation.md#12-navigation--information-architecture--not-every-feature-is-a-menu-item)).
Procurement currently lives under the **Procurement Management** sidebar group
(`src/assets/data/menu-items.js`, key `procurement-management`, lines ~792–825):

| Feature | Tier | Placement |
|---------|:----:|-----------|
| Raised Requisitions For Purchase | A | `procurement-management/raised-requisitions-for-purchase` |
| Request For Quotation (RFQ) | A | `procurement-management/request-for-quotation` |
| Supplier Quotation | A | `procurement-management/supplier-quotation` |
| Comparative Statement | A | `procurement-management/comparative-statement` |
| Purchase Order | A | `procurement-management/purchase-order` |
| **Vendor Bill** | A | **missing — add** `procurement-management/vendor-bill` |
| **Purchase Payable** | A (read-only) | **missing — add** `procurement-management/purchase-payable` |
| **Terms & Conditions** | D (Setup) | **missing — add** under a Procurement *Setup* group |
| Procurement Accounting Config | D (Setup) | **missing — add** under Setup |
| Debit Note | C | reached from QC (inventory module), **no procurement menu item** |

> **Anomaly (menu):** the sidebar exposes only the five pipeline pages. Vendor Bill, Purchase Payable,
> Terms & Conditions and Accounting Config have backend APIs but no menu entry — add them per the table.

---

## 4. Where "underneath" is documented

Every action triggers server-side effects (PO generation, GRN accrual, GL journals, signatory
routing). This guide names the backend service behind each action; the deep explanation lives in the
backend docs:

- Module overview: [`../README.md`](../README.md) · cross-module wiring:
  [`../module_integration/procurement_integration_map.md`](../module_integration/procurement_integration_map.md)
- Per-feature backend workflow docs are linked from each frontend feature doc.
