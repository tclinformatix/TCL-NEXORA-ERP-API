# Procurement Costing & Tax Framework — Tax Codes, AIT & Dynamic Landed Cost

**Last reviewed:** 2026-06-23 · branch `farhan_inventory_management`
**Apps touched:** `accounting.tax_management`, `procurement.purchase_order`, `procurement.purchase_payable`, `procurement.vendor_bill`, `inventory_management.manage_material_recieve`, `accounting`.

> _As an accounts officer, I want VAT and withholding (AIT) to come from a tax master,
> flow from the PO through receipt to the vendor bill, and be visible at every stage — and
> I want freight to be capitalised only on the items that actually incur it and then be
> clearable by the transporter's invoice._

This document explains **how the tax and landed-cost components are controlled, how they
connect across the procure-to-pay chain, and how to set them up.** It complements
[`../vendor_bill/vendor_bill_grni_workflow.md`](../vendor_bill/vendor_bill_grni_workflow.md)
(the bill lifecycle) and [`../README.md`](../README.md) (the overall flow).

---

## 1. The two frameworks at a glance

```
                         ┌──────────────── TAX (visibility + GL routing) ───────────────┐
PO line  ──(tax codes)──►│ VAT% / AIT% snapshot ─► GRN/Payable tax_amount ─► Vendor Bill │──► Input VAT (Dr) / AIT Payable (Cr)
                         └──────────────────────────────────────────────────────────────┘

                         ┌──────────────── LANDED COST (capitalise + clear) ────────────┐
GRN lines ─(allocation)─►│ transport/handling ─► Inventory (Dr) + Landed-Cost Clearing  │──► FREIGHT Vendor Bill ─► clears
                         │                                       (Cr, freight portion)  │     (transporter AP)
                         └──────────────────────────────────────────────────────────────┘
```

- **Tax** is *informational + GL routing*: it never changes inventory cost (VAT is
  recoverable, AIT is withheld). It propagates so you don't retype it and can see it at
  each stage.
- **Landed cost** *is capitalised* into inventory (IAS 2) and is now split off into its own
  clearing account so a transporter's bill can settle it independently.

---

## 2. Tax framework — how it is controlled

### 2.1 Tax Code master (`accounting.tax_management.TaxCode`)
The single source of truth for a tax rate and where it posts.

| Field | Meaning |
|---|---|
| `code` / `name` | e.g. `VAT15`, `AIT5` |
| `tax_type` | `VAT_INPUT` (recoverable) · `WITHHOLDING_AIT` (deducted) · `OTHER` |
| `rate` | percentage (e.g. `15.000`) |
| `gl_account` | account this tax routes to — Input VAT (asset) for VAT, AIT/tax-authority payable for withholding |
| `is_withholding` / `is_recoverable` | auto-derived from `tax_type` on save |

CRUD: `GET/POST/PUT/DELETE /api/accounting/tax-codes/...` (`TaxCodeViewSet`).

### 2.2 Propagation — connected across stages
1. **PO line** references `vat_tax_code` / `ait_tax_code`. On every recalculation
   ([`recalculate_po_totals`](../../../procurement/purchase_order/utils/purchase_order_utils.py))
   the code's `rate` **snapshots** into `value_added_tax_percentage` /
   `advance_income_tax_percentage`, and the VAT/AIT amounts are computed. Snapshotting means
   historical amounts never drift if a code's rate later changes.
2. **GRN approval** computes tax **proportional to received quantity** and writes it to
   `PurchasePayableRecord.tax_amount` and per-line `vat_amount` / `ait_amount`
   ([`grn_approval_service._create_payable_record`](../../../inventory_management/manage_material_recieve/utils/grn_approval_service.py)).
   Tax is **not** added to `total_amount` (clearing basis stays goods + landed).
3. **Vendor Bill** create **defaults** each line's tax codes + rates from the source PO line
   (`VendorBillService._resolve_line_tax`) — no retyping. Manual override allowed.
4. **Vendor Bill posting** routes each tax to its **tax-code GL account** (falling back to the
   config's `input_vat_account` / `ait_payable_account`):
   `Dr Input VAT … / Cr AIT Payable …`. Net real AP = gross − discount + VAT − AIT + other.

### 2.3 Seeing tax at every stage (`TaxSummaryService`)
A single helper ([`accounting/tax_management/utils/tax_summary_service.py`](../../../accounting/tax_management/utils/tax_summary_service.py))
produces a uniform breakdown — `lines[{tax_code, type, base, rate, amount, is_withholding}]`
plus `total_vat` and `total_withholding_ait`. It is surfaced on:
- **PO** — per-line VAT/AIT amounts + header totals.
- **Purchase Payable detail** — `tax_summary` block (from line vat/ait).
- **Vendor Bill detail** and the **`/match/`** response — `tax_summary` block.

```
tax_summary example (bill):
  VAT15  base 50000  rate 15  amount 7500   (added, recoverable)
  AIT5   base 50000  rate 5   amount 2500   (withheld)
  total_vat 7500 · total_withholding_ait 2500
```

---

## 3. Landed-cost framework — how it is controlled

> **What "landed cost" is.** The cost of getting goods to your warehouse on top of the
> supplier's unit price — here, the **transport** and **load/unload (handling)** charges
> entered on the GRN. Under IAS 2 these are part of the cost of inventory, so they are
> **capitalised** into the item's unit cost (not expensed). The PO/supplier price clears
> through GR-IR; the freight/handling clears through a **separate landed-cost clearing
> account** so a transporter's invoice can settle it independently of the goods invoice.
>
> ```
> landed unit cost (what hits stock) = PO unit price (base) + allocated freight/handling per unit
> ```

### 3.1 Dynamic allocation per item
The GRN header carries `landed_cost_allocation_method`
([`GoodsReceiptNote`](../../../inventory_management/manage_material_recieve/models.py)):

| Method | Behaviour |
|---|---|
| `EXPLICIT` (default) | each line capitalises **its own** `transport_cost + load_unload_cost`. A line with zero bears **no** freight — truly per-item dynamic. |
| `BY_VALUE` | header total spread across lines by goods value (received × unit price). |
| `BY_QUANTITY` | header total spread by received quantity. |

The single allocator
[`GRNStockPostingService.compute_line_landed_base`](../../../inventory_management/manage_material_recieve/utils/grn_stock_posting_service.py)
is reused by both the inventory unit cost **and** the journal split, so capitalised cost and
the GL credit always agree.

### 3.2 GR-IR vs Landed-cost clearing — connected to the bill
GRN approval now **splits the credit**:

```
Dr Inventory (goods + landed, per item category)
  Cr GR-IR Clearing (default_ap_account)        = goods value      [supplier-tagged]
  Cr Landed-Cost Clearing (landed_cost_clearing_account) = freight  [supplier-tagged]
```

The `PurchasePayableRecord` tracks both buckets: `gross_amount` (goods) vs
`landed_cost_amount` (freight), and reconciles them separately as
`billed_amount` and `billed_landed_amount`.

### 3.3 Clearing the freight — FREIGHT Vendor Bill
Freight is settled one of two ways (both supported):
- **Same supplier** — add `charge_type = FREIGHT/HANDLING` lines to a normal `GOODS` bill.
- **Separate transporter** — raise a `bill_type = FREIGHT` Vendor Bill against the transporter
  `Supplier` (pass `supplier` in the create payload). Discover billable accruals via
  `GET /api/procurement/vendor-bill/billable-landed-grns/`.

Posting a freight line:
```
Dr Landed-Cost Clearing (freight amount)
Dr Input VAT (if any)
  Cr Accounts Payable (transporter)   [transporter-tagged]
  Cr AIT Payable (if any)
```
It increments `PurchasePayableRecord.billed_landed_amount` and does **not** touch PO
`billed_quantity` (freight is not goods billing). Freight lines skip the goods price/qty
three-way match (no PO price), so they never raise a goods variance.

### 3.4 How to *get* landed cost — where it is computed, stored and read

| You want… | Where it lives | How to get it |
|---|---|---|
| The **rule** (single source of truth) | [`GRNStockPostingService.compute_line_landed_base(grn_line, grn)`](../../../inventory_management/manage_material_recieve/utils/grn_stock_posting_service.py) → freight/handling capitalised on a line (base currency). `_compute_landed_unit_cost` adds it per unit to the PO price. | Both the inventory unit cost and the journal split call this **same** method, so capitalised cost and the GL credit always agree. |
| **Inputs** you enter | GRN header `landed_cost_allocation_method`, `transport_cost_exchange_rate`; GRN line `transport_cost`, `load_unload_cost` ([`models.py`](../../../inventory_management/manage_material_recieve/models.py)) | Set on the GRN before approval; header `total_transport_cost` / `total_load_unload_cost` are auto-summed from the lines. |
| **Capitalised into stock** | `InventoryStockLedger.unit_cost` and `WarehouseStockBalance.average_unit_cost` (weighted-avg, IAS 2) | Read the stock ledger / balance for the item — the landed amount is already inside the unit cost. |
| **Accrued (the liability split)** | `PurchasePayableRecord.landed_cost_amount` (freight booked) vs `gross_amount` (goods); `billed_landed_amount` (freight already invoiced) | `GET /api/procurement/payable/...` — the payable detail carries both buckets. |
| **Still owed to the transporter** (uncleared accrual) | `landed_cost_amount − billed_landed_amount > 0` | `GET /api/procurement/vendor-bill/billable-landed-grns/?supplier=&purchase_order=` — lists GRNs with freight left to bill, and the remaining amount per GRN. |
| **In the GL** | GRN journal: `Cr landed_cost_clearing_account` (the freight portion). FREIGHT bill: `Dr landed_cost_clearing_account`. | Read the GRN / Vendor Bill journal entries; the clearing account nets to zero once the transporter bill posts. |

So "getting" the landed cost depends on which view you need: it is **inside the stock unit
cost** (capitalised), **broken out on the payable record** (`landed_cost_amount`), **listed as
an outstanding accrual** via `/billable-landed-grns/`, and **visible in the GL** on the
landed-cost clearing account.

---

## 4. End-to-end worked example

PO line: 100 units @ 500, `VAT15`, `AIT5`. GRN receives 100 with 400 freight on this line.

| Stage | What you see | GL |
|---|---|---|
| PO | line VAT 7,500 · AIT 2,500 · line_total 50,000 + 7,500 − 2,500 | — |
| GRN approve | Inventory 50,400 capitalised; payable `tax_amount` 10,000 (VAT+AIT) for visibility | Dr Inventory 50,400 / Cr GR-IR 50,000 / Cr Landed Clearing 400 |
| Goods Vendor Bill | `/match/` shows VAT 7,500, AIT 2,500, net payable 55,000 | Dr GR-IR 50,000 + Dr Input VAT 7,500 / Cr AP 55,000 + Cr AIT 2,500 |
| Freight Vendor Bill (transporter) | clears the 400 accrual | Dr Landed Clearing 400 / Cr Transporter AP 400 |

After both bills: GR-IR clearing and Landed-cost clearing both net to zero.

---

## 5. Setup checklist (do this once per company)

1. **Chart of accounts** — create/identify the GL accounts:
   - GR-IR clearing ("dummy AP" control, LIABILITY)
   - Real Accounts Payable (LIABILITY)
   - Input VAT recoverable (ASSET)
   - AIT / withholding payable (LIABILITY)
   - Purchase Price Variance (EXPENSE)
   - Landed-Cost clearing (LIABILITY control)
2. **Tax codes** — `POST /api/accounting/tax-codes/create/` for each rate, e.g.
   `VAT15` (type `VAT_INPUT`, gl = Input VAT) and `AIT5` (type `WITHHOLDING_AIT`, gl = AIT Payable).
3. **ProcurementAccountingConfig** (one per company) — set:
   - `default_ap_account` → **GR-IR clearing** (control account, not real AP)
   - `default_grn_journal`, `vendor_bill_journal` → PURCHASE journals
   - `grni_ap_account` → **real AP**
   - `input_vat_account`, `ait_payable_account`, `purchase_price_variance_account`
   - `landed_cost_clearing_account`
   - `price_tolerance_percentage` (e.g. `5.000`)
4. **Open fiscal period** covering posting dates; **ERPSignatoryEngine** for `vendorbill`.
5. **Per document**: choose the PO line tax codes; choose the GRN
   `landed_cost_allocation_method` (default `EXPLICIT`) and enter per-line transport where it
   applies.

> The Vendor Bill posting service raises a clear `ValidationError` naming any missing config
> account, so setup gaps fail loudly rather than mis-post.

---

## 6. What's deferred (by design)

- **Discounts** beyond the existing line trade discount, **PO advance / down-payments**, and
  **settlement (cash) discounts** are intentionally out of scope (to be handled with the
  payment flow). Line discounts still capitalise; on the bill, residual discount/other-charge
  differences ride the PPV plug until then.
- Freight on a `GOODS` bill and a separate transporter `FREIGHT` bill are both supported;
  multi-currency freight beyond the GRN's `transport_cost_exchange_rate` is not modelled.

---

### 🔧 Updating this doc
When you change a tax type, allocation method, clearing split, or config account: update the
tables here, the setup checklist, and refresh `Last reviewed`. Enums are the source of truth
in `accounting/tax_management/models.py`,
`inventory_management/manage_material_recieve/models.py` (`LandedCostAllocationMethod`), and
`procurement/vendor_bill/models.py` (`BillType` / `ChargeType`).
