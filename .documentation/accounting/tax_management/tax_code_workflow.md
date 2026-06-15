# Tax Management — Tax Code Workflow

**Last reviewed:** 2026-06-14 · branch `farhan_accounting`
**Apps touched:** `accounting.tax_management` (`TaxCode`), `procurement` (PO line, Vendor Bill line), `accounting` (`Account`).

> _As a finance configurer, I want one master of tax rates — recoverable Input VAT vs. withholding
> AIT — each routing to its GL account, so procurement documents apply tax consistently and history
> never drifts when a rate later changes._

Source: [`accounting/tax_management/models.py`](../../../accounting/tax_management/models.py).

---

## 1. Model
| Field | Meaning |
|---|---|
| `code` / `name` | short id (`VAT15`, `AIT5`) + label (unique per company) |
| `tax_type` | `VAT_INPUT` / `WITHHOLDING_AIT` / `OTHER` |
| `rate` | percentage, e.g. `15.000` |
| `gl_account` | GL account the tax routes to (Input VAT asset / AIT payable liability) |
| `is_withholding` | deducted from supplier payment |
| `is_recoverable` | reclaimable (not a cost) |
| `is_active` | usable on documents |

`save()` keeps the booleans consistent with `tax_type`: `WITHHOLDING_AIT` ⇒ withholding & not
recoverable; `VAT_INPUT` ⇒ recoverable & not withholding.

---

## 2. How tax flows into procurement

```mermaid
flowchart LR
    TC[TaxCode] -->|referenced + rate snapshot| POL[PO line]
    POL --> BILL[Vendor Bill line]
    BILL -->|VAT_INPUT| VAT[Dr input_vat_account]
    BILL -->|WITHHOLDING_AIT| AIT[Cr ait_payable_account]
```

- The **rate snapshots** onto the document, so a later rate change never alters posted history.
- `VAT_INPUT` → debited to its `gl_account` (recoverable Input VAT) on the bill.
- `WITHHOLDING_AIT` → credited to its `gl_account` (AIT / tax-authority payable), deducted from the
  supplier payment.

The procurement accounts these tie to (`input_vat_account`, `ait_payable_account`) live on
`ProcurementAccountingConfig` — see the
[module integration map](../module_integration/accounting_integration_map.md) and
[costing & tax framework](../../procurement/costing_and_tax/costing_tax_framework.md).

---

## 3. Setup (onboarding)
1. Create the Input VAT (asset) and AIT Payable (liability) accounts in the COA.
2. Create tax codes pointing at them:
   - `VAT15` · `VAT_INPUT` · 15% · → Input VAT
   - `AIT5` · `WITHHOLDING_AIT` · 5% · → AIT Payable
3. Wire the same accounts into `ProcurementAccountingConfig`.

`/accounting/tax-codes/…` ([`tax_management/views/tax_code_viewset.py`](../../../accounting/tax_management/views/tax_code_viewset.py)).

> **Company scope (2026-06):** the viewset resolves its company via
> `UserAccessServiceUtils.get_scoped_company()` — it honours a `?company_uuid=` (or `company`/
> `company_id`) override for multi-company users and falls back to the user's own company (was
> previously hard-locked to the user's company).

---

## 4. What's NOT built yet
- `OTHER` tax type has no dedicated posting behaviour beyond its `gl_account`.
- Output VAT / sales-side tax is not modelled here (procurement input side only).
