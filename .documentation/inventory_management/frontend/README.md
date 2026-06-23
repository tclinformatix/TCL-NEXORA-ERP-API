# Inventory Management — Frontend Implementation Guide

**Audience:** the frontend team building inventory screens in the Next.js **TCL HRM SITE** app.
**Last reviewed:** 2026-06-22 · branch `farhan_inventory_management`

> This guide tells you **what to build and exactly how to wire it to the API** — feature by feature.
> It is the frontend companion to the backend workflow docs in
> [`../`](../README.md) (the parent folder). Where this guide says _"what happens underneath"_, the
> backend docs explain the server-side cascade in depth — links are provided in every feature doc.

---

## 0. How to read this guide

1. **Read [`00_foundation.md`](00_foundation.md) first.** It defines everything that repeats across
   features: the API-client pattern, auth + company scoping, pagination, the response envelope,
   permissions, the **universal document lifecycle** (`DRAFT → PENDING_APPROVAL → APPROVED`), the
   **button-visibility matrix**, the signatory-approval widget, and the shared TypeScript types and
   reusable HRM components. Feature docs assume you know it and won't repeat it.
2. **Then open the feature doc** you're implementing. Every feature doc has the **same 9 sections**
   (see below), so once you've built one document feature, the next is mostly fill-in-the-blanks.
3. **Each feature doc lists its Prerequisites up front** — the master data, configuration, and upstream
   state that must exist before the feature can be used. Surface these as pre-flight checks / disabled
   buttons so users aren't dropped into a dead-end form.

### The 9 sections in every feature doc
1. Overview & where it fits (mermaid)
2. **Prerequisites** (master data · configuration · upstream features / cross-module state)
3. Backend & cross-module integration running underneath
4. Variable glossary (every field + display guidance)
5. Status state machine + button-visibility matrix
6. Screens to build (List · Detail · Create/Edit form · Action modals)
7. Exact API contracts (verb, path, TS request/response, filters, permissions)
8. Workflow mermaid
9. Client-side validation & edge cases

---

## 1. Feature catalogue

| # | Doc | What the user does here |
|---|-----|-------------------------|
| — | [`00_foundation.md`](00_foundation.md) | **Read first** — shared conventions, types, lifecycle, components |
| 01 | [`01_item_master.md`](01_item_master.md) | Maintain UoMs, conversions, item categories/sub-categories, items, suppliers, batches, serials; view item analytics |
| 02 | [`02_warehouse_and_bin.md`](02_warehouse_and_bin.md) | Maintain warehouses and bin locations |
| 03 | [`03_goods_receipt_note.md`](03_goods_receipt_note.md) | Receive goods against a PO into QUARANTINE (GRN) |
| 04 | [`04_quality_control_and_debit_note.md`](04_quality_control_and_debit_note.md) | Inspect received goods, accept/reject, raise supplier debit notes |
| 05 | [`05_material_issue.md`](05_material_issue.md) | Issue/consume stock to a project / cost center |
| 06 | [`06_stock_transfer.md`](06_stock_transfer.md) | Move stock between warehouses |
| 07 | [`07_stock_adjustment_and_physical_count.md`](07_stock_adjustment_and_physical_count.md) | Write stock on/off; run a physical count and reconcile variance |
| 08 | [`08_opening_stock.md`](08_opening_stock.md) | Load go-live opening balances |
| 09 | [`09_stock_views_and_analytics.md`](09_stock_views_and_analytics.md) | Read-only stock balances, ledger, valuation/aging/ABC/GL-reconciliation dashboards |

---

## 2. The inventory frontend surface, at a glance

```mermaid
flowchart TD
    subgraph Masters["① Masters (CRUD — build first)"]
      ITM[Item / UoM / Category]
      WH[Warehouse / Bin]
    end
    subgraph Inbound["② Inbound"]
      GRN[Goods Receipt Note]
      QC[QC Inspection]
      DN[Debit Note]
    end
    subgraph Stock["③ Stock (read-only)"]
      BAL[Balances + Ledger]
      AN[Analytics dashboards]
    end
    subgraph Outbound["④ Outbound / Internal"]
      MI[Material Issue]
      TR[Stock Transfer]
      ADJ[Adjustment / Physical Count]
      OPN[Opening Stock]
    end

    Masters --> Inbound
    Masters --> Outbound
    GRN --> QC --> DN
    Inbound --> Stock
    Outbound --> Stock
    OPN -.go-live seed.-> Stock
```

**Build order recommendation:** Masters → Warehouse/Bin → Stock views (so you can _see_ the effects) →
Opening Stock → GRN → QC/Debit Note → Material Issue → Transfer → Adjustment/Count → Analytics.

---

## 3. The two screen archetypes

Almost every screen in this module is one of two shapes:

- **Master CRUD** (item, UoM, category, warehouse, bin, batch, serial): a filterable table + a
  create/edit modal + an active/inactive toggle. No approval, no GL. Covered by docs 01–02.
- **Approval Document** (GRN, QC, Material Issue, Transfer, Adjustment, Opening Stock, Debit Note): a
  header + line items, a `DRAFT → PENDING_APPROVAL → APPROVED` lifecycle driven by the signatory engine,
  with `reject` and `reverse`. The canonical spec lives in [`00_foundation.md`](00_foundation.md#the-universal-document-ux-pattern);
  each feature doc only documents its **deltas** (its own fields, prerequisites, and side effects).

Physical Count (doc 07) is a small third shape: a count sheet with a `DRAFT → COUNTED → ADJUSTED`
lifecycle that _spawns_ a Stock Adjustment document.

---

## 4. Where "underneath" is documented

Every action in this module triggers server-side effects (stock ledger writes, GL journals, PO/payable
updates, signatory routing). This guide names the backend service behind each action; the deep
explanation lives in the backend docs:

- Module overview & invariants: [`../README.md`](../README.md), [`../roadmap/inventory_roadmap_and_integration.md`](../roadmap/inventory_roadmap_and_integration.md)
- Stock model, valuation, bin/batch/serial/FIFO/reservation: [`../stock_management/stock_ledger_and_valuation.md`](../stock_management/stock_ledger_and_valuation.md)
- Per-feature backend workflow docs: linked from each frontend feature doc.

> **Sibling guide — Procurement frontend.** The GRN's upstream (Purchase Order) and the Debit Note that
> QC raises both live in the procurement module. See the
> [Procurement Frontend Guide](../../procurement/frontend/README.md). The Debit Note has no procurement
> screen — it is built from the QC disposition documented in [`04_quality_control_and_debit_note.md`](04_quality_control_and_debit_note.md).
