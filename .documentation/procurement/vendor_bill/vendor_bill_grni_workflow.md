# Vendor Bill / GRNI — Three-Way Match Workflow

**Last reviewed:** 2026-06-03 · branch `farhan_procurement_management`
**Apps touched:** `procurement.vendor_bill`, `procurement.purchase_payable`, `procurement.purchase_order`, `procurement.transaction_log`, `accounting`, `system_manager.signatory_layer`.

> _As an accounts-payable officer, I want to match a supplier's invoice against the
> purchase order and the goods actually received, see the variances and taxes before I
> commit, and — only once it checks out — post the bill to our real Accounts Payable so
> the supplier is owed exactly the right amount._

---

## 1. Where it sits in Procure-to-Pay

```
PO APPROVED → GRN APPROVED ──(Dr Inventory / Cr GR-IR Clearing)──► PurchasePayableRecord (clearing accrual)
                                                                          │
                                                  Vendor Bill (3-way match: PO ↔ GRN ↔ Invoice)
                                                                          │
                              POSTED ──(Dr Clearing + Input VAT / Cr Real AP + AIT + PPV)──► real Accounts Payable
                                                                          │
                                          clearing record → BILLED · PO → PARTIALLY/FULLY_BILLED
```

The GRN already accrues a liability against a **GR-IR clearing / "dummy AP"** control
account (the `ProcurementAccountingConfig.default_ap_account`). The Vendor Bill is the step
that **verifies the supplier invoice and moves that accrual into the real Accounts Payable**.

> **Taxes & freight:** how VAT/AIT tax codes propagate and how dynamic landed cost is
> capitalised and cleared (incl. `bill_type=FREIGHT` transporter bills, `charge_type`, and
> tax-code GL routing) is documented in
> [`../costing_and_tax/costing_tax_framework.md`](../costing_and_tax/costing_tax_framework.md).
> Bill lines carry `vat_tax_code` / `ait_tax_code` (defaulted from the PO line) and a
> `charge_type` (GOODS / FREIGHT / HANDLING); a `tax_summary` block appears on the detail and
> `/match/` responses.

---

## 2. Two-account / GR-IR model

| Account (in `ProcurementAccountingConfig`) | Role | Touched by |
|---|---|---|
| `default_ap_account` | **GR-IR clearing / dummy AP** (control, supplier-tagged) | GRN credits it; Vendor Bill debits it |
| `grni_ap_account` | **Real Accounts Payable** (from Accounts) | Vendor Bill credits it |
| `input_vat_account` | Recoverable Input VAT (asset) | Vendor Bill debits it |
| `ait_payable_account` | Withholding tax (AIT) payable | Vendor Bill credits it |
| `purchase_price_variance_account` | Purchase Price Variance (PPV) | Vendor Bill debits/credits the balancing plug |
| `vendor_bill_journal` | PURCHASE journal for bill entries | Vendor Bill |
| `price_tolerance_percentage` | Max abs unit-price variance % before EXCEPTION | three-way match |

> **No change to the GRN journal flow** — only the *interpretation* of `default_ap_account`
> changes (it is now a clearing/control account). Configure it as a clearing account and add a
> separate real AP account in `grni_ap_account`.

---

## 3. Data model

| Model | Key fields |
|---|---|
| **VendorBill** | `bill_no` (`{COMPANY}-BILL-{YYMMDD}-{serial}`), `supplier_invoice_no` (unique per supplier), `supplier_invoice_date`, `company`, `purchase_order`, `supplier`, `payable_records` (M2M → clearing records), `status`, `match_status`, `gross_amount`/`discount_amount`/`vat_amount`/`ait_amount`/`other_charges`/`total_payable`/`price_variance_amount`, `currency`/`exchange_rate`/`total_payable_base`, `journal_entry`, `ap_account`, `clearing_account`, `is_system_created=False` |
| **VendorBillLineItem** | `grn_line`, `po_line`, `item`, `po_unit_price`, `received_quantity`, `clearing_unit_cost`, `billed_quantity`, `invoice_unit_price`, `vat_percentage`/`vat_amount`, `ait_percentage`/`ait_amount`, `discount_amount`, `line_total`, `price_variance`, `quantity_variance`, `line_match_status` |
| **ProcurementAccountingConfig** (extended) | + `vendor_bill_journal`, `grni_ap_account`, `input_vat_account`, `ait_payable_account`, `purchase_price_variance_account`, `price_tolerance_percentage` |
| **PurchasePayableRecord** (extended) | + `billed_amount`; `PayableStatus` gains `BILLED` |

---

## 4. State machines

```
VendorBill:
  DRAFT ──(submit-approval, blocks if any EXCEPTION line)──► PENDING_APPROVAL ──(signatory approve → posting cascade)──► POSTED
    │                                                              └──(reject)──► REJECTED
    └──(reject)──► REJECTED
  POSTED ──(reverse)──► REVERSED

Per-line / overall match_status:  MATCHED · VARIANCE (within tolerance) · EXCEPTION (over tolerance / over-billed)
```

```mermaid
stateDiagram-v2
  [*] --> DRAFT
  DRAFT --> PENDING_APPROVAL: submit-approval (no EXCEPTION lines)
  DRAFT --> REJECTED: reject
  PENDING_APPROVAL --> POSTED: signatory approve → posting cascade
  PENDING_APPROVAL --> REJECTED: signatory / manual reject
  POSTED --> REVERSED: reverse
```

---

## 5. Three-way match rules ([`three_way_match_service.py`](../../../procurement/vendor_bill/utils/three_way_match_service.py))

Per line:
- **Quantity** — `billed_quantity` must be ≤ `available_to_bill` = `grn_line.received_quantity` −
  Σ `billed_quantity` on other live (DRAFT/PENDING/POSTED) bills. Over that → `EXCEPTION`.
- **Price** — `price_variance = (invoice_unit_price − po_unit_price) × billed_quantity`.
  `variance% = |invoice − po| / po × 100`. `0` → `MATCHED`; `≤ tolerance` → `VARIANCE`;
  `> tolerance` → `EXCEPTION`. PO price `0` with invoice `> 0` → `EXCEPTION`.
- **Tax** — `vat_amount`, `ait_amount` computed on the taxable base (`gross − discount`).

Overall `match_status` = worst line status. The `/match/` endpoint returns the full
summary (PO value, received value, invoice value, VAT, AIT, net payable, variance, and
MATCHED/VARIANCE/EXCEPTION counts) **before** submission.

---

## 6. Journal on posting ([`vendor_bill_journal_service.py`](../../../procurement/vendor_bill/utils/vendor_bill_journal_service.py))

Base currency, posted to `vendor_bill_journal`, `external_model = VendorBill`:

```
Dr  GR-IR Clearing (default_ap_account)   = Σ billed_qty × po_unit_price (base)   [supplier-tagged]
Dr  Input VAT (input_vat_account)         = Σ vat
Dr  Purchase Price Variance               = balancing plug (if unfavorable)
      Cr  Accounts Payable (grni_ap_account) = total_payable (base)               [supplier-tagged]
      Cr  AIT Payable (ait_payable_account)  = Σ ait
      Cr  Purchase Price Variance            = balancing plug (if favorable)
```

The PPV line is a balancing plug = `(real AP + AIT) − (clearing + Input VAT)`, capturing the
goods price variance net of invoice discounts / other charges, so the entry always balances.

| Event | Dr | Cr | Clearing record | PO |
|---|---|---|---|---|
| Bill POSTED | Clearing, Input VAT, (PPV) | Real AP, AIT, (PPV) | `billed_amount +=`, → `BILLED` when fully billed | `billed_quantity +=`, → `PARTIALLY/FULLY_BILLED` |
| Bill REVERSED | (reversal entry, swapped) | | `billed_amount −=`, `BILLED → OUTSTANDING` | `billed_quantity −=`, status recomputed |

---

## 7. Posting cascade ([`vendor_bill_service.py`](../../../procurement/vendor_bill/utils/vendor_bill_service.py))

On signatory approval (`post_approval_logic` → `_execute_posting_cascade`), inside `@transaction.atomic`:
1. Re-validate the three-way match (no EXCEPTION lines; config accounts present; period OPEN).
2. Post the GL entry; link `journal_entry`, snapshot `ap_account` + `clearing_account`.
3. Update each linked `PurchasePayableRecord`: `billed_amount +=`, flip to `BILLED` when fully invoiced.
4. Update PO: `po_line.billed_quantity +=`; recompute PO status `PARTIALLY_BILLED` / `FULLY_BILLED`.
5. Write a `ProcurementTransactionLog` (`BILL_POSTED`).
6. Set `VendorBill.status = POSTED`.

Reversal (`reverse`) mirrors this: `PostingEngine.reverse_entry`, decrement `billed_amount` /
PO `billed_quantity`, status → `REVERSED`, log `BILL_REVERSED`.

---

## 8. Validations

- `create`: PO exists + has supplier; ≥1 line; each GRN line belongs to the PO, its GRN is
  `APPROVED` & not reversed and has a payable record; `billed_quantity > 0`;
  `supplier_invoice_no` unique per supplier.
- `update`: only `DRAFT` bills.
- `submit-approval`: only `DRAFT`; **blocks if any line is `EXCEPTION`** (over tolerance / over-billed).
- `post` (cascade): config must define `grni_ap_account`, `input_vat_account`,
  `ait_payable_account`, `purchase_price_variance_account`, `vendor_bill_journal`; OPEN fiscal period.
- `reverse`: only `POSTED`; reason required.

---

## 9. API endpoints

Mounted under `/api/procurement/vendor-bill/` ([`vendor_bill/urls.py`](../../../procurement/vendor_bill/urls.py)).

| Method | Path | Purpose |
|---|---|---|
| GET | `/fetch/` | list bills (filters: `status`, `match_status`, `supplier`, `purchase_order`, `date_from`, `date_to`) |
| GET | `/billable-grns/?supplier=&purchase_order=` | GRN lines available to bill (goods) |
| GET | `/billable-landed-grns/?supplier=&purchase_order=` | GRNs with uncleared freight accrual (for transporter bills) |
| POST | `/create/` | create a DRAFT bill from selected GRN lines |
| GET | `/{id}/detail/` | full bill + lines + GL refs |
| PUT | `/{id}/update/` | edit a DRAFT bill |
| GET | `/{id}/match/` | three-way match statistics (pre-submission check) |
| POST | `/{id}/submit-approval/` | DRAFT → PENDING_APPROVAL (blocks on EXCEPTION) |
| POST | `/{id}/reject/` | reject (pre-posting) |
| POST | `/{id}/reverse/` | POSTED → REVERSED |

API request bodies (apidog-ready) live in
[`procurement/vendor_bill/docs/vendor_bill_apidog.json`](../../../procurement/vendor_bill/docs/vendor_bill_apidog.json).

### Sample request bodies

`POST /create/`
```json
{
  "purchase_order": "<PO_UUID>",
  "supplier_invoice_no": "SUP-INV-2026-0001",
  "supplier_invoice_date": "2026-06-03",
  "supplier_invoice_received_date": "2026-06-03",
  "exchange_rate": "1.000000",
  "other_charges": "0.000",
  "remarks": "June delivery invoice",
  "line_items": [
    {
      "grn_line": "<GRN_LINE_UUID>",
      "billed_quantity": "100.000",
      "invoice_unit_price": "500.000",
      "vat_percentage": "15.000",
      "ait_percentage": "5.000",
      "discount_amount": "0.000"
    }
  ]
}
```

`PUT /{id}/update/`
```json
{
  "supplier_invoice_no": "SUP-INV-2026-0001-R1",
  "other_charges": "250.000",
  "line_items": [
    { "id": "<BILL_LINE_UUID>", "invoice_unit_price": "505.000", "vat_percentage": "15.000" }
  ]
}
```

`POST /{id}/reject/`  → `{ "rejection_reason": "Invoice totals do not match delivery" }`
`POST /{id}/reverse/` → `{ "reason": "Wrong supplier invoice posted" }`

---

## 10. Services (where logic lives)

| Service | File | Responsibility |
|---|---|---|
| `ThreeWayMatchService` | `vendor_bill/utils/three_way_match_service.py` | per-line + summary match math, tolerance classification |
| `VendorBillJournalPostingService` | `vendor_bill/utils/vendor_bill_journal_service.py` | builds + posts the GL entry (mirrors GRN journal service) |
| `VendorBillService` | `vendor_bill/utils/vendor_bill_service.py` | create/update/submit/post/reverse + cascade; signatory callbacks |
| `VendorBillRequestUtils` | `vendor_bill/utils/vendor_bill_request_utils.py` | request-scoped HTTP wrappers |

Signatory wiring: `system_manager/signatory_layer/erp_signatory_approval/utils.py` dispatch
maps route `vendorbill` → `VendorBillService.{post_approval_logic, post_rejection_logic, get_main_status}`.

---

## 11. Tests

`tests/procurement_management/test_vendor_bill.py` — 24 tests: three-way match math,
tolerance boundaries, over-billing, `bill_no` generation, journal balance + accounts + PPV,
full posting cascade, multi-GRN consolidation, variance/exception submission gating, reversal,
and validation guards.

Run: `python manage.py test tests.procurement_management.test_vendor_bill`.

---

## 12. What's NOT built yet / TODO

- Payment/settlement of `VendorBill` (settled_amount fields exist; flow out of scope).
- Invoice discounts / other charges currently ride the PPV plug rather than dedicated accounts.
- No manual non-GRN, expense-only vendor bills yet — every line still traces to a GRN line
  (freight lines trace to the GRN that accrued the landed cost).

> **Landed-cost clearing is built** (was previously listed here as a gap): the landed-cost
> (transport/handling) portion of the GRN accrual is cleared by a `bill_type=FREIGHT` Vendor
> Bill — either `charge_type=FREIGHT/HANDLING` lines on a goods bill (same supplier) or a
> separate transporter bill. Discover billable accruals via `/billable-landed-grns/`. See
> [`../costing_and_tax/costing_tax_framework.md`](../costing_and_tax/costing_tax_framework.md) §3.

---

### 🔧 Updating this doc
When you change a Vendor Bill status, validation, tolerance rule, or endpoint: update the
state machine + match rules + journal table + API table here, refresh `Last reviewed`, and keep
§12 honest. Status enums are the source of truth in
[`procurement/vendor_bill/models.py`](../../../procurement/vendor_bill/models.py).
