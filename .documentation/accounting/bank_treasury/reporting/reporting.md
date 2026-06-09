# Bank & Treasury Reporting

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.reports.bank_treasury` (read-only over `accounting` + module records).

> _As a finance lead, I want operational and treasury registers drawn straight from the ledger and live
> document state, so the numbers always reconcile to the GL._

---

## Reports ([`report_viewset.py`](../../../accounting/reports/bank_treasury/views/report_viewset.py))

| Report | Endpoint | Source / logic |
|---|---|---|
| Bank Book | `report/bank-treasury/bank-book/?bank_account=&date_from=&date_to=` | `JournalLine` on the tagged account, running balance |
| Bank Balance Summary | `report/bank-treasury/bank-balance-summary/?company=` | derived balance per active account |
| Outstanding Cheques | `report/bank-treasury/outstanding-cheques/?company=` | outgoing cheques `ISSUED`/`PRESENTED` |
| Deposits in Transit | `report/bank-treasury/deposits-in-transit/?company=` | incoming cheques `RECEIVED`/`DEPOSITED` |
| Outstanding Loans | `report/bank-treasury/outstanding-loans/?company=` | loans `ACTIVE`/`DEFAULTED` + balances |
| Open LC Register + LC Liability | `report/bank-treasury/open-lc-register/?company=` | non-closed LCs; liability = Σ(amount − margin) |
| Active / Expiring Guarantees | `report/bank-treasury/active-guarantees/?company=&expiring_before=` | live BGs, optional expiry filter |

All figures are derived; balances count `POSTED`/`REVERSED` journal lines (so reversals net out).

## What's NOT built yet
- Export to CSV/XLSX/PDF (the existing `accounting/reports/accounting_movement` export pattern can be applied).
- Liquidity / treasury-exposure / working-capital dashboards beyond the registers above.
