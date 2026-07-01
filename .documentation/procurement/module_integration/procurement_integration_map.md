# Procurement — Cross-Module Integration Map

**Last reviewed:** 2026-06-23 · branch `farhan_project_management`
**Apps covered:** the boundaries between `procurement.*` and `requisition_management`,
`supplier_management`, `inventory_management` (GRN/QC/stock), `accounting` (GL/AP/tax/currency/payment),
and `system_manager.signatory_layer`.

> This is the one-page wiring diagram for procurement. Each feature has its own deep doc (linked
> below); this map shows **what data crosses the boundary, in which direction, and what it triggers**.

---

## 1. End-to-end Procure-to-Pay

```mermaid
flowchart TD
    subgraph REQ[requisition_management]
      R1[Requisition APPROVED]
    end
    subgraph PROC[procurement]
      RPO[RequisitionRaisedForPO]
      RFQ[RFQ → SupplierQuotation → CS]
      PO[PurchaseOrder]
      PAY[PurchasePayableRecord]
      DN[ProcurementDebitNote]
      VB[VendorBill]
      TC[TermsandConditions]
      LOG[(TransactionLog)]
    end
    subgraph INV[inventory_management]
      GRN[Goods Receipt Note]
      QC[QC Inspection]
      STK[Stock ledger]
    end
    subgraph ACC[accounting]
      GL[Journal / JournalEntry]
      TAX[TaxCode]
      CUR[Currency]
      PAYM[payment_management]
    end

    R1 --> RPO
    RPO -->|Flow A| PO
    RPO -->|Flow B| RFQ --> PO
    TC -.snapshot.-> PO
    PO -->|received_quantity ↑| GRN
    GRN -->|accrual cascade| PAY
    GRN -->|Dr Inv / Cr GR-IR clearing| GL
    GRN --> QC --> DN
    DN -->|Dr AP / Cr Inv| GL
    DN -->|reduce| PAY
    DN -->|withdraw QUARANTINE| STK
    PO -->|billed_quantity ↑| VB
    VB -->|Dr clearing / Cr real AP + VAT/AIT| GL
    VB -->|billed_amount ↑ → BILLED| PAY
    TAX -.rates.-> PO
    CUR -.base currency.-> PO
    PAYM -->|settle| PAY
    PROC --> LOG
```

---

## 2. Boundary table

| From | To | What crosses | Trigger / mechanism |
|------|----|--------------|---------------------|
| `requisition_management` | `procurement` | Approved `Requisition` + `RequisitionLineItem` | `raise_for_po` (must be APPROVED); sets `raised_for_purchase_order` |
| `procurement` (raise) | `procurement` (RFQ/PO) | line selection + quantity ceiling | `from_raised_po` PO / RFQ from raise |
| `procurement.quotation` | `procurement.purchase_order` | awarded prices, `source_rfq`, `source_comparison_award` | CS approval → `_generate_pos_from_cs` |
| `supplier_management` | `procurement` | `Supplier` (also `SubsidiaryEntity` for AP subledger) | PO supplier, payable supplier, debit-note supplier |
| `accounting.tax_management` | `procurement` | `TaxCode` rate + GL routing | snapshots onto PO/quotation/bill lines |
| `accounting` | `procurement` | `Currency`, base currency (`CompanyAccountingConfig`) | PO currency + exchange |
| `procurement.purchase_order` | `inventory_management` (GRN) | PO + lines (status must be APPROVED/SENT_TO_VENDOR/PARTIALLY_RECEIVED) | GRN created against PO |
| `inventory_management` (GRN) | `procurement.purchase_order` | `received_quantity` ↑, PO → PARTIALLY/FULLY_RECEIVED | GRN approval cascade |
| `inventory_management` (GRN) | `procurement.purchase_payable` | `PurchasePayableRecord` (OUTSTANDING) | GRN approval `_create_payable_record` |
| `inventory_management` (GRN) | `accounting` | **Dr Inventory / Cr GR-IR clearing** (+ landed clearing) | GRN approval GL post |
| `inventory_management.quality_control` | `procurement.purchase_debit_note` | QC reject/scrap/conditional → debit note | `create_for_qc_*` |
| `procurement.purchase_debit_note` | `inventory_management` (stock) | withdraw QUARANTINE qty / reduce AVAILABLE value | posting cascade A |
| `procurement.purchase_debit_note` | `accounting` | **Dr AP / Cr Inv** (RETURN/PRICE_ADJ) or **Dr Loss / Cr Inv** (SCRAP) | posting cascade B |
| `procurement.purchase_debit_note` | `procurement.purchase_payable` | reduce payable (except SCRAP) | posting cascade C |
| `procurement.vendor_bill` | `procurement.purchase_order` | `billed_quantity` ↑, PO → PARTIALLY/FULLY_BILLED | bill posting |
| `procurement.vendor_bill` | `procurement.purchase_payable` | `billed_amount` ↑ → BILLED | bill posting |
| `procurement.vendor_bill` | `accounting` | **Dr GR-IR clearing / Cr real AP** + input VAT + AIT (+ PPV) | bill posting |
| `accounting.payment_management` | `procurement.purchase_payable` | `settled_amount`, PARTIALLY_PAID/FULLY_PAID | AP settlement |
| `system_manager.signatory_layer` | `procurement` (PO/CS/DN/Bill) | approval routing → status transitions | `post_approval_logic` / `post_rejection_logic` hooks |

---

## 3. The GR-IR two-account model (key accounting concept)

Procurement uses a **two-account GR-IR** scheme so the goods-received and invoice-received events stay
separable:

1. **GRN approval:** `Dr Inventory / Cr GR-IR clearing (`default_ap_account`)` — goods received, not yet
   invoiced.
2. **Vendor Bill posting:** `Dr GR-IR clearing / Cr real AP (`grni_ap_account`)` (+ input VAT, − AIT,
   ± PPV) — clearing nets to zero once everything received is invoiced.
3. **Debit Note posting:** `Dr AP / Cr Inventory` (return) reduces both stock and the payable.
4. **Payment:** settles the real AP via `accounting.payment_management`.

All GL routing comes from one place: **`ProcurementAccountingConfig`** (one per company). See
[purchase_payable §2](../purchase_payable/purchase_payable_workflow.md#2-data-model) and the
[costing & tax framework](../costing_and_tax/costing_tax_framework.md).

---

## 4. Status-propagation summary

| Document | Status moved by | Source |
|----------|-----------------|--------|
| `RequisitionRaisedForPO` | PO create (`PO_CREATED`), PO approval (`PO_APPROVED`), RFQ publish (`RFQ`) | PO utils + quotation utils |
| `PurchaseOrder` | submit/approve/reject/cancel; GRN approval (received); bill posting (billed) | PO utils + GRN service + bill service |
| `SupplierQuotationComparison` | submit/approve/reject; signatory hooks | quotation utils |
| `PurchasePayableRecord` | GRN (OUTSTANDING), bill (BILLED), payment (PAID), GRN reversal (REVERSED) | GRN/bill/payment services |
| `ProcurementDebitNote` | submit; signatory approval → posting cascade (POSTED) | debit note service |
| `VendorBill` | submit/approve/reject/reverse | bill service |

---

## 5. Feature docs index

- [Requisition → Raised-for-PO](../requisition_to_po/requisition_raised_for_po_workflow.md)
- [RFQ → Supplier Quotation → Comparative Statement](../quotation/rfq_quotation_comparison_workflow.md)
- [Purchase Order](../purchase_order/purchase_order_workflow.md)
- [Purchase Payable](../purchase_payable/purchase_payable_workflow.md)
- [Purchase Debit Note](../purchase_debit_note/purchase_debit_note_workflow.md)
- [Vendor Bill / GRNI](../vendor_bill/vendor_bill_grni_workflow.md)
- [Costing & Tax](../costing_and_tax/costing_tax_framework.md)
- [Terms & Conditions](../terms_and_conditions/terms_and_conditions_workflow.md)
- [Transaction Log](../transaction_log/transaction_log_workflow.md)

Related cross-module docs:
- Inventory: [GRN](../../inventory_management/good_reciept_note/GRN_workflow.md) ·
  [QC + Debit Note](../../inventory_management/quality_control/qc_and_debit_note_workflow.md) ·
  [Stock ledger & valuation](../../inventory_management/stock_management/stock_ledger_and_valuation.md)
- Accounting: [Accounting integration map](../../accounting/module_integration/accounting_integration_map.md)

---

### 🔧 Updating this doc
This map is the single source of truth for cross-module wiring. When any boundary changes (a new GL
leg, a status propagation, a new event), update §2/§3/§4 and refresh **Last reviewed**.

---

## Subcontractor RA bills (Planning & Forecasting Phase 11 — hybrid AP)

Construction **subcontractor RA bills** are first-class Phase-11 documents (`SubcontractorRABill`)
that post the net payable into the **existing AP layer** — they do **NOT** reuse the PO/GRN/GR-IR
goods pipeline (a `WorkOrder`/package is its own commitment, not a PO).

- On **certify** (`construction-billing`): post `Dr WIP/Subcontract / Cr AP (+ retention payable,
  advance recovery, material recovery, AIT, VAT)` via `PostingEngine`; a `ProcurementTransactionLog`
  row (`SUBCONTRACT_RA_POSTED`, goods FKs left null) records it in the procurement/AP transaction trail.
- On **pay**: a real `accounting.payment_management.Payment` (VENDOR, allocated to the RA bill)
  settles it (`SUBCONTRACT_RA_PAID`).
- **No** `PurchasePayableRecord` / `PurchaseOrder` / `GoodsReceiptNote` / `VendorBill` records are
  created. Recognised cost is the GL WIP debit (picked up by planning `sync_actuals`).

```mermaid
flowchart LR
    WO["WorkOrder / SubcontractPackage<br/>(own commitment — NOT a PO)"] --> RA["SubcontractorRABill"]
    RA -->|certify| GL["PostingEngine<br/>Dr WIP / Cr AP (+ legs)"]
    RA -->|certify| TXN["ProcurementTransactionLog<br/>SUBCONTRACT_RA_POSTED (goods FKs null)"]
    RA -->|pay| PAY["payment_management.Payment<br/>Dr AP / Cr Bank · SUBCONTRACT_RA_PAID"]
    subgraph NotUsed["NOT created (hybrid rule)"]
        PO["PurchaseOrder"]
        GRN["GoodsReceiptNote"]
        VB["VendorBill"]
        PPR["PurchasePayableRecord"]
    end
    RA -. bypasses .-> NotUsed
```

**Why hybrid?** `PurchasePayableRecord` hard-requires a GRN + PO (the goods pipeline). A subcontract
has neither — a `WorkOrder`/package *is* the commitment. So the RA bill posts the AP GL directly and
settles with a real `Payment`, while still appearing in the procurement/AP transaction ledger via
`ProcurementTransactionLog`. The vendor master (`supplier_management.Supplier`) is shared with goods
procurement, and withholding (AIT) uses the same tax treatment.

See [construction README §10](../../planning_and_forecasting/construction/README.md) (I1/I2).
