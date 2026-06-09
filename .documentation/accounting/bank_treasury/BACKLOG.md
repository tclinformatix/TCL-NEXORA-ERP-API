# Bank & Treasury — Backlog / Not-Yet-Built

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`

This is the honest list of features that are **not built yet** after Phases 1–4. Keep it current: when
you build one of these, remove it here and update the relevant module doc's "What's NOT built yet" section.

---

## 1. Cross-module gaps (biggest)

- **No AR / Accounts Receivable module** — there is no customer or AR-invoice model. Receipts allocate
  against free-text invoice references, and cash forecasting can't pull AR inflows. Auto-allocation
  (oldest-open-first) is stubbed. *(Affects: receipts, cash forecasting.)*
- **No payroll / project forecast sources** — `ForecastSource` lists `PAYROLL` / `PROJECT` / `PROC` but
  only AP, loan schedules, and treasury maturities actually feed the forecast (no payroll-schedule model
  wired in). *(Affects: cash forecasting.)*
- **AP has no due date** — AP outflows in the forecast bucket at the payable's `created_at`, not a real due
  date. *(Affects: cash forecasting accuracy.)*

## 2. Per-module edges

- **Bank reconciliation** — `MatchType.SPLIT` is modelled but the subset-sum solver isn't wired
  (auto + fuzzy + manual + adjustment work).
- **Electronic banking** — generated files are readable CSV / MT103 approximations, not full bank-spec
  NACHA / ISO 20022 `pain.001` layouts; no inbound `pain.002` status auto-import (settlement is recorded
  manually).
- **Treasury** — no mark-to-market for bonds or early-liquidation P&L (the `LIQUIDATED` status exists but
  no partial-sale flow); interest is capitalised into the asset rather than an interest-receivable account.
- **Loan** — only equal-principal + reducing-balance interest (no EMI / amortised schedule); no
  penal-interest / overdue handling or explicit `DEFAULTED` transition endpoint.
- **Trade finance (LC / BG)** — exposure is reported off-balance-sheet (registers + memo totals), not
  posted to contingent-liability GL memo accounts; no LC ↔ GRN / inventory linkage or partial settlements.
- **FX revaluation** — caller supplies foreign balances + rates per line (no auto-detection of FX balances,
  no auto rate pull from `FxRate`, no automatic period-end reversal of unrealized runs).
- **Cheque** — no stale-cheque auto-expiry job; cheque "printing" only increments `print_count` (no
  PDF / MICR template); deposit slips clear cheques individually (no consolidated single clearing entry).
- **Cash management** — positions are computed on demand; no scheduled end-of-day `CashPositionSnapshot`
  job; concentration is descriptive (no automated sweep / pooling postings).

## 3. Reporting / platform

- **Report exports (CSV / XLSX / PDF)** aren't wired for the bank-treasury reports — the existing
  `accounting/reports/accounting_movement` export pattern can be applied.
- **Liquidity / treasury-exposure / working-capital dashboards** beyond the registers aren't built.
- **Payment batches** — `PaymentBatch` models exist but batch release / post endpoints are a later phase
  (EFT generation operates on payment IDs directly instead).
