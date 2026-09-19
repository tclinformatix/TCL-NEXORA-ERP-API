# Vendor advances, oldest-first settlement & payables reports: deployment runbook

Run these in order on the target environment. Each step says how to check it before moving on.
Rehearsed on **true_test** (`NEXORA_ERP_TRUE_TEST_PROD`) on 2026-09-19. Production (`TCL-ERP-PROD`)
has **not** been touched: run it there only after a fresh backup and sign-off.

Set the environment once per shell, e.g. `export PROJECT_ENVIRONMENT=prod`.

## 0. Backup
Take a full database backup and note its file name. Every later step is either additive (new
columns and tables) or dry-run-first, but the backup is the rollback.

## 1. Migrations
```
python manage.py migrate --plan
python manage.py migrate
```
Expected new migrations (all additive: nullable or defaulted columns, new tables):

| App | Migration |
|---|---|
| payment_management | 0003_allocation_sequence_cost_center, 0004_vendor_advances_and_adjustments |
| procurement | 0031_vendor_advances_and_adjustments |
| receipt_management | 0002_vendor_advances_and_adjustments (adds the SUPPLIER_REFUND receipt type) |
| manage_material_recieve | 0011_grn_line_challan_quantity |

Check: `migrate --plan` then prints "No planned migration operations."

## 2. Supplier Advance account (Accounts decides which)
In **Procurement Accounting Config**, set **Supplier Advance Account** for each company. It must be
an **ASSET** posting account that carries the supplier sub-ledger. Until it is set, advance
payments and advance adjustments are refused with a clear message. Paying bills keeps working.

On true_test this is still blank. `10843 Suppliers` looks like a candidate; Accounts must confirm.

## 3. Permissions & menu
The new features are **Vendor Adjustment** (list, create, update, submit, approve, reject, cancel, post,
reverse), **Vendor Advance** (view), and **Vendor Bill → hold**.
```
# ERP Backend
python manage.py export_permission_registry
# HRM Backend
python manage.py sync_menu_features
```
Then grant the new actions to the right roles in HRM. If approvals should go through a signatory
chain, add a chain for **Vendor Adjustment** in Signatory setup. Without one, adjustments follow
the plain maker-checker flow.

## 4. Backfill existing data (dry run first)
```
python manage.py backfill_vendor_credits                      # dry run: prints, saves nothing
python manage.py backfill_vendor_credits --commit             # after reviewing the dry run
```
What it registers (no journal is written; the ledger already holds these amounts):
- **Payment remainders**: posted vendor payments whose bill allocations fell short of the amount.
  Each shortfall becomes an AP credit.
- **Debit-note excesses**: bills credited beyond what they owed. Each excess becomes an AP credit.

It is idempotent: a second run skips everything already registered.

Optional: **opening advances** paid before go-live and not yet in any ledger. This step posts
Dr Supplier Advance / Cr the contra account:
```
python manage.py backfill_vendor_credits --company <company_id> --opening-csv advances.csv --contra-account <code>
python manage.py backfill_vendor_credits --company <company_id> --opening-csv advances.csv --contra-account <code> --commit
```
CSV columns: `key, supplier (vendor id or vendor_code), advance_date (YYYY-MM-DD), amount,
[ait_withheld], [po_no], [project_code], [remarks]`.

true_test result: 0 payment remainders, 0 debit-note excesses.

## 5. Reconcile (read-only)
```
python manage.py reconcile_vendor_subledger
```
For each supplier it compares the GL (AP and Supplier Advance, posted vouchers only) with the open
documents. It exits 1 if any difference is **unexplained**. Explained differences are listed with
their reason, typically a bill voucher still waiting in Finance's approval queue.

true_test result: one supplier (M/S Mocca Poultry and Fish Feed) differs by 21,449,560.000.
The whole amount is explained by bill vouchers awaiting Finance. Exit 0.

## 5b. Audit older vendor payments (read-only)
```
python manage.py audit_vendor_payments
```
This lists two problems in payments made before this release:
- **Cheques written for the gross amount:** the cheque no longer matches the net amount
  (amount − AIT withheld). Cheques not yet issued correct themselves the next time their payment
  is edited, submitted or released. An issued cheque must be cancelled and rewritten.
- **Foreign-currency payments that left an FX difference in AP:** the payment was posted at a
  rate different from the bill's. Accounts books the listed residue per supplier by journal:
  a positive residue is Dr Realized FX loss / Cr AP; a negative one is Dr AP / Cr Realized FX gain.

The command exits 1 if it finds anything. true_test result: nothing to correct.

New payments need the **realized FX gain/loss accounts** in Treasury Accounting Config when they
settle a bill at a different rate. Without them, posting is refused with a message saying so.

## 6. Smoke test in the app
1. **Payments → New → Vendor**: pick a vendor and enter an amount. The bill waterfall fills the
   oldest bills first. Any leftover can become an advance. The journal preview balances.
2. **Advance-only payment**: run it through submit, approve, release and post. It appears in
   Procurement → Vendor Adjustment → open credits.
3. **Vendor Adjustment**: set that advance against a bill, then submit, approve and post. The
   bill's settlement card shows the adjustment and the new open amount.
4. **Procurement Reports**: open Vendor Statement, Bill-wise Payment History, Delivery-wise Bill
   Statement (pick a vendor) and Vendor Advance Register. Each should preview and export to PDF
   and Excel.

## Rollback
Reverse any documents posted during the smoke test through the app. The code rollback is the
previous release. The new columns and tables can stay: old code ignores them. Restore the
step 0 backup only if data was damaged.
