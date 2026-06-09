# Cash Forecasting — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.cash_forecasting`, `accounting.cash_management`, `procurement.purchase_payable`, `accounting.loan_management`, `accounting.treasury_management`.

> _As a treasurer, I want a forward cash projection that pulls expected outflows and inflows from the live
> ledger and sub-ledgers, so I can see the rolling closing balance and plan liquidity._

---

## 1. Sources & logic

```mermaid
flowchart LR
    OPEN[Opening = company available cash] --> ROLL[Rolling closing per bucket]
    AP[AP open payables\n remaining] -->|outflow| ROLL
    LOAN[Loan schedule\n unpaid installments] -->|outflow| ROLL
    TRE[Treasury maturities\n principal + accrued] -->|inflow| ROLL
```

- **Opening** = `CashPositionService.company_position(...).available`.
- **AP outflows** = open `PurchasePayableRecord` remaining (`total − settled`).
- **Loan outflows** = unpaid `LoanRepaymentSchedule` installments by `due_date`.
- **Treasury inflows** = ACTIVE instruments (`principal + accrued`) at `maturity_date`.
- Lines carry a `confidence` weight; `summary()` groups by `bucket_date` with a **rolling closing balance**.

Horizons (`ForecastHorizon`): `DAILY / WEEKLY / MONTHLY / QUARTERLY / ANNUAL` (label for the run).

## 2. Data model
`CashForecast` (`horizon`, `as_of`, `opening_balance`) · `CashForecastLine` (`bucket_date`, `source`,
`inflow`, `outflow`, `confidence`). Source: [`cash_forecasting/models.py`](../../../accounting/cash_forecasting/models.py).

## 3. API ([`forecast_viewset.py`](../../../accounting/cash_forecasting/views/forecast_viewset.py))
`cash-forecast/`: `generate` (POST `{company, horizon, as_of}` → returns summary), `{id}/summary`.

## 4. What's NOT built yet
- **Payroll / projects / AR** sources are stubbed (`ForecastSource` enum lists them) — the ERP has no AR
  invoice or payroll-schedule model wired in yet, so only AP, loan and treasury sources feed the forecast.
- AP has no due-date field, so AP outflows bucket at the payable's `created_at`.
