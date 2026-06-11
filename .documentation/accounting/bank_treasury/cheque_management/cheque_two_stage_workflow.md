# Cheque Management — Two-Stage Clearing Workflow

**Last reviewed:** 2026-06-08 · branch `farhan_procurement_management`
**Apps touched:** `accounting.cheque_management`, `accounting.bank_management`, `accounting.payment_management`, `accounting.receipt_management`, `accounting.journal`.

> _As a treasury officer, I want cheques tracked through their real lifecycle — issued, presented,
> cleared (or bounced) for outgoing; received, deposited, cleared for incoming — with the bank balance
> changing only when the cheque actually clears, so that "outstanding cheques" and "cheques in hand" are
> always visible and reconcilable._

---

## 1. The two-stage clearing model

Cash hits the **Bank GL only at clearing**. Between issue/receipt and clearing, the value sits in a
clearing account, which is exactly the "outstanding cheques" / "cheques in hand" reconciling item.

| Event | Debit | Credit |
|---|---|---|
| **Outgoing** issue (stage-1) | Accounts Payable (supplier) | `outstanding_cheques_clearing` |
| **Outgoing** clear (stage-2) | `outstanding_cheques_clearing` | Bank |
| **Incoming** receipt (stage-1) | `cheques_in_hand` | Accounts Receivable (payer) |
| **Incoming** clear (stage-2) | Bank | `cheques_in_hand` |
| Bounce (pre-clear) | reverse the **stage-1** entry | |
| Bounce fee (optional) | `cheque_bounce_fee_expense` | Bank |

Each cheque carries two entries: `posted_journal_id` (stage-1) and `clearing_journal_entry` (stage-2).
Config accounts live in `TreasuryAccountingConfig` (added with this module).

```mermaid
flowchart LR
    subgraph OUT[Outgoing cheque]
      I1[Issue: Dr AP / Cr Outstanding-Clearing] --> C1[Clear: Dr Outstanding-Clearing / Cr Bank]
    end
    subgraph IN[Incoming cheque]
      I2[Receive: Dr Cheques-in-Hand / Cr AR] --> C2[Clear: Dr Bank / Cr Cheques-in-Hand]
    end
```

---

## 2. Data model

| Model | Key fields |
|---|---|
| **ChequeBook** | `bank_account`, `cheque_book_no`, `prefix`, `first_page_number`/`last_page_number`/`total_pages`, `status` (ACTIVE/CLOSED) |
| **ChequeLeaf** | `cheque_book`, `cheque_page_number`, `numeric_number`, `status` (AVAILABLE/USED/VOID) |
| **Cheque** | `direction` (ISSUED/RECEIVED), `company`, `project`, `cost_center`, `account` (AP or AR), `subsidiary_entity`, `journal_type`, `bank_account`, `cheque_book`/`cheque_leaf`, `cheque_number`, `amount`, `cheque_date`, `status`, `is_post_dated`, operational dates (`presented/deposited/cleared/bounced`), `bounce_reason`/`bounce_note`, `posted_journal_id` (stage-1), `clearing_journal_entry` (stage-2), `bounce_fee_txn` |
| **DepositSlip / DepositSlipItem** | batch received cheques for deposit |
| **ChequeStatusHistory** | transition audit (`acted_by` nullable + `acted_by_name`) |

Source: [`cheque_management/models.py`](../../../accounting/cheque_management/models.py).

---

## 3. State machines (`ChequeStatus`)

### Outgoing (ISSUED)
```
DRAFT ─issue─► ISSUED ─present─► PRESENTED ─clear─► CLEARED
  │              │                   │
cancel        stop/bounce        stop/bounce
  ▼              ▼                   ▼
CANCELLED      STOPPED/BOUNCED   STOPPED/BOUNCED
```
```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> ISSUED: issue (consume leaf; stage-1 unless PDC)
    DRAFT --> CANCELLED: cancel (void leaf)
    ISSUED --> PRESENTED: present
    ISSUED --> CLEARED: clear (stage-2)
    PRESENTED --> CLEARED: clear (stage-2)
    ISSUED --> STOPPED: stop (reverse stage-1)
    PRESENTED --> STOPPED: stop
    ISSUED --> BOUNCED: bounce (reverse stage-1)
    PRESENTED --> BOUNCED: bounce
```

### Incoming (RECEIVED)
```
RECEIVED ─deposit─► DEPOSITED ─clear─► CLEARED
   │                   │
 bounce              bounce
   ▼                   ▼
 BOUNCED             BOUNCED
```
```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> DEPOSITED: deposit (attach to slip)
    RECEIVED --> CLEARED: clear (stage-2)
    DEPOSITED --> CLEARED: clear (stage-2)
    RECEIVED --> BOUNCED: bounce/return (reverse stage-1)
    DEPOSITED --> BOUNCED: bounce/return
```

---

## 4. Post-dated cheques (PDC)

An outgoing PDC is **issued without GL** (leaf consumed, status ISSUED). The stage-1 entry is posted only
when the cheque date arrives, via `post-due-pdc`; clearing then proceeds normally. Use `GET cheque/pdc-register`
to list PDCs not yet settled.

```mermaid
flowchart LR
    PDC[Issue PDC\n no GL] -->|cheque date reached| POST[post-due-pdc\n Dr AP / Cr Clearing]
    POST --> CLR[clear\n Dr Clearing / Cr Bank]
```

---

## 5. Integration with Payments & Receipts

```mermaid
sequenceDiagram
    participant Pay as Payment (method=CHEQUE)
    participant Chq as Cheque
    participant GL as Ledger
    Pay->>Chq: release → issue (consume leaf, status ISSUED)
    Pay->>GL: post → stage-1 (Dr AP / Cr Outstanding-Clearing)
    Note over Chq: cheque.posted_journal_id = payment entry
    Chq->>GL: clear → stage-2 (Dr Clearing / Cr Bank) + WITHDRAWAL bank txn
```

- **Payment by cheque:** the payment posts stage-1 (crediting `outstanding_cheques_clearing` instead of
  Bank). The cheque's `clear` posts stage-2 and the cash-leg `BankTransaction`.
- **Receipt by cheque:** the receipt posts stage-1 (debiting `cheques_in_hand`). The incoming cheque's
  `clear` posts stage-2.
- **Bounce of a linked cheque** reverses the linked **document**: a payment is reversed (AP rolled back via
  `APSettlementService.rollback_payment`); a receipt is reversed. A standalone cheque reverses its own
  stage-1 entry.

---

## 6. Bounce handling

```mermaid
flowchart TD
    B[bounce] --> CHK{Linked doc?}
    CHK -->|Payment POSTED| RP[PaymentService.reverse\n AP rollback + reversal entry]
    CHK -->|Receipt POSTED| RR[ReceiptService.reverse]
    CHK -->|Standalone| RS[reverse stage-1 entry]
    RP --> FEE
    RR --> FEE
    RS --> FEE{fee_amount > 0?}
    FEE -->|yes| F[Dr Bounce-Fee Expense / Cr Bank]
    FEE -->|no| DONE[status → BOUNCED]
    F --> DONE
```

A `CLEARED` cheque cannot bounce (reverse the clearing instead).

---

## 7. Validations

| Rule | Enforced in |
|---|---|
| Only `DRAFT` outgoing can be issued; leaf must be `AVAILABLE` | `issue` / `consume_leaf` |
| PDC defers stage-1; `post-due-pdc` only when not already posted & not payment-linked | `post_due_pdc` |
| Only `ISSUED/PRESENTED/RECEIVED/DEPOSITED` can clear | `clear` |
| `CLEARED` cannot bounce | `bounce` |
| Posted cheque cannot be cancelled (use stop/bounce) | `cancel` |
| Subsidiary tagging on AP/AR account per sub-ledger policy | `Cheque.save` + posting service |

---

## 8. API ([`views/cheque_viewset.py`](../../../accounting/cheque_management/views/cheque_viewset.py))

| Method | Path | Body / notes |
|---|---|---|
| POST | `cheque-book/create/` | `{bank_account, cheque_book_no, prefix, first_page_number, last_page_number}` |
| GET | `cheque-book/{id}/leaves/` · POST `cheque-book/{id}/close/` | — |
| GET | `cheque/fetch/?company=&direction=&status=` · `cheque/pdc-register/` | — |
| POST | `cheque/create-issued/` | `{company, project, cost_center, account, subsidiary_entity, journal_type, bank_account, cheque_book, cheque_leaf, cheque_number, amount, cheque_date, payee_name, is_post_dated}` |
| POST | `cheque/create-received/` | `{…, account: AR, drawer_name}` |
| POST | `cheque/{id}/issue/` `present/` `post-due-pdc/` `stop/` `cancel/` | outgoing |
| POST | `cheque/{id}/deposit/` `receive-post/` | incoming |
| POST | `cheque/{id}/clear/` | `{clear_date}` (both directions) |
| POST | `cheque/{id}/bounce/` | `{reason, note, fee_amount}` |
| POST | `deposit-slip/create/` · `deposit-slip/{id}/add-cheques/` | `{company, bank_account, slip_number, deposit_date, cheques:[…]}` |

---

## 9. Audit
`ChequeStatusHistory` per transition; the two journal links (`posted_journal_id`, `clearing_journal_entry`)
and `bounce_fee_txn` make the full cash trail traceable. Reversals never delete history.

## 10. What's NOT built yet
- No automatic stale-cheque expiry job (stale-dated cheques are handled manually via bounce/stop).
- Cheque printing produces a `print_count` only; no PDF/MICR template.
- Deposit slips group received cheques but don't yet post a consolidated single clearing entry (each cheque
  clears individually).
