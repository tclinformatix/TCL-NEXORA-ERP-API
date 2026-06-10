# Trade Finance — Letter of Credit & Bank Guarantee

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.trade_finance`, `accounting.bank_management`, `accounting.journal`.

> _As a trade-finance officer, I want to open Letters of Credit and issue Bank Guarantees, track their
> margin, commission and charges, and settle / claim / release them — each cash movement a balanced entry._

---

## 1. Letter of Credit

State (`LCStatus`): `APPLICATION → APPROVED → ISSUED → (AMENDED) → (SHIPPED) → SETTLED → CLOSED`
(+ `CANCELLED`, `EXPIRED`).

```mermaid
stateDiagram-v2
    [*] --> APPLICATION
    APPLICATION --> APPROVED: approve
    APPROVED --> ISSUED: issue (post margin + commission)
    ISSUED --> AMENDED: amend
    ISSUED --> SHIPPED: ship
    AMENDED --> SHIPPED: ship
    ISSUED --> SETTLED: settle
    SHIPPED --> SETTLED: settle
    SETTLED --> CLOSED: close
```

**Journal matrix** ([`trade_finance_service.py`](../../../accounting/trade_finance/utils/trade_finance_service.py)):

| Event | Debit | Credit |
|---|---|---|
| Issue — margin | LC Margin (asset) | Bank |
| Issue — commission + charges | Commission Expense | Bank |
| Settle | Settlement (AP / Inventory) = amount | LC Margin (release) + Bank (balance) |

`margin_amount` defaults to `amount × margin_pct%` if not supplied. Amendments/shipments are tracked in
`LCAmendment` / `LCShipment`.

## 2. Bank Guarantee

Types (`BGType`): `BID_BOND`, `PERFORMANCE`, `RETENTION`, `ADVANCE`.
State (`BGStatus`): `DRAFT → ISSUED → (AMENDED) → (CLAIMED) → RELEASED` (+ `EXPIRED`).

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> ISSUED: issue (post margin + commission)
    ISSUED --> CLAIMED: claim (Dr Claim Exp / Cr Bank)
    ISSUED --> RELEASED: release (Dr Bank / Cr Margin)
    CLAIMED --> RELEASED: release
```

| Event | Debit | Credit |
|---|---|---|
| Issue — margin | BG Margin (asset) | Bank |
| Issue — commission | Commission Expense | Bank |
| Claim | Claim Expense | Bank |
| Release | Bank | BG Margin (release) |

## 3. Data model
`LetterOfCredit`, `LCAmendment`, `LCShipment`, `BankGuarantee`, `BGClaim`.
Source: [`trade_finance/models.py`](../../../accounting/trade_finance/models.py).

## 4. API ([`trade_finance_viewset.py`](../../../accounting/trade_finance/views/trade_finance_viewset.py))
- `letter-of-credit/`: `fetch`, `{id}/get`, `create`, `{id}/approve`, `{id}/issue` `{issue_date}`,
  `{id}/amend`, `{id}/ship`, `{id}/settle` `{settle_date}`, `{id}/close`.
- `bank-guarantee/`: `fetch` (`?expiring_before=`), `{id}/get`, `create`, `{id}/issue`, `{id}/claim`
  `{claim_date, amount}`, `{id}/release`.

## 5. What's NOT built yet
- LC/BG liability is reported off-balance-sheet (register + memo total in reports); no contingent-liability
  GL memo accounts are posted.
- LC shipment ↔ inventory/GRN linkage and partial settlements are not modelled.
