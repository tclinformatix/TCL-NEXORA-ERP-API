# Cash Management — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.cash_management`, `accounting.bank_management`, `accounting.cheque_management`.

> _As a treasurer, I want a real-time view of cash — per account, per company, and across the group —
> showing what is actually available after restrictions and uncleared cheques._

---

## 1. What it computes (all derived — no stored balances)

```
available = GL balance − active restricted cash − outstanding (uncleared) outgoing cheques
```
```mermaid
flowchart LR
    GL[GL balance\n derived] --> AVL[Available]
    RES[Restricted cash tags] -->|subtract| AVL
    OUT[Outstanding outgoing cheques\n ISSUED / PRESENTED] -->|subtract| AVL
    AVL --> CO[Company position\n Σ accounts]
    CO --> GP[Group position\n Σ companies]
```

- **GL balance** via `BankAccountService.get_gl_balance` (POSTED/REVERSED lines on the tagged account).
- **Restricted** = active `RestrictedCashTag` rows (escrow / lien / margin).
- **Outstanding cheques** = outgoing cheques still `ISSUED`/`PRESENTED` (two-stage: bank not yet moved).
- **Concentration** ranks accounts by available balance (idle-cash analysis).

## 2. Data model
`RestrictedCashTag` (`bank_account`, `reason`, `amount`, `release_date`, `is_active`) ·
`CashPositionSnapshot` (optional cached snapshot).
Source: [`cash_management/models.py`](../../../accounting/cash_management/models.py).

## 3. API ([`cash_viewset.py`](../../../accounting/cash_management/views/cash_viewset.py))
`cash-management/`: `bank-position` `?bank_account=&as_of=`, `company-position` `?company=`,
`group-position` `?companies=`, `concentration` `?company=`, `restrict` (POST), `{id}/release-restriction`.

## 4. What's NOT built yet
- Snapshots are computed on demand; no scheduled end-of-day snapshot job persists `CashPositionSnapshot`.
- Cash concentration is descriptive (ranking) — no automated sweep/pooling postings.
