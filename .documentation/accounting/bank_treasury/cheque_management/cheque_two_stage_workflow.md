# Cheque Management — Direct-Method Outgoing / Two-Stage Incoming + Industry-Standard Printing

**Last reviewed:** 2026-07-16 · branch `farhan_accounting`
**Apps touched:** `accounting.cheque_management`, `accounting.bank_management`, `accounting.payment_management`, `accounting.receipt_management`, `accounting.journal`.

> **What changed on 2026-07-16 (outgoing cheques → direct method):** outgoing cheques no longer use an
> `outstanding_cheques_clearing` GL account. Bank is credited **at issue** (the direct method); an
> uncleared outgoing cheque is a **bank-reconciliation item** (tracked by cheque status), not a GL
> balance. Clearing an outgoing cheque posts **no** journal entry. The clearing account is **deprecated**
> and retained only to settle cheques issued before the cutover (grandfathered — see §1.1). **Incoming
> cheques are unchanged** and remain two-stage (`cheques_in_hand` is a legitimate undeposited-instrument
> asset). Printing (§8) is unaffected.

> _As a treasury officer, I want outgoing cheques to reduce Book-Bank when I issue them (so my cash
> position reflects committed funds), with the uncleared ones showing up as outstanding-cheque
> reconciling items against the passbook; and I want incoming cheques held as "cheques in hand" until
> they clear._

---

## 1. The posting model

**Outgoing = direct method.** Bank GL moves at **issue**. The uncleared cheque is an outstanding-cheque
reconciling item (derived from `Cheque.status IN (ISSUED, PRESENTED)`), not a GL balance. **Incoming =
two-stage**, cash hits Bank GL only at clearing; before that it sits in `cheques_in_hand`.

| Event | Debit | Credit |
|---|---|---|
| **Outgoing** issue | Accounts Payable (supplier) | **Bank** (+ POSTED WITHDRAWAL bank txn) |
| **Outgoing** clear | — no GL entry (status only; bank txn matched by reconciliation) | |
| **Incoming** receipt (stage-1) | `cheques_in_hand` | Accounts Receivable (payer) |
| **Incoming** clear (stage-2) | Bank | `cheques_in_hand` |
| Bounce (pre-clear) | reverse the **stage-1** entry (+ bank txn → REVERSED) | |
| Bounce fee (optional) | `cheque_bounce_fee_expense` | Bank |

Outgoing cheques carry a single stage-1 entry (`posted_journal_id`); `clearing_journal_entry` stays
null (no stage-2). Incoming cheques still carry both. Config accounts live in `TreasuryAccountingConfig`.

```mermaid
flowchart LR
    subgraph OUT[Outgoing cheque — direct]
      I1[Issue: Dr AP / Cr Bank] --> C1[Clear: status only, no GL]
    end
    subgraph IN[Incoming cheque — two-stage]
      I2[Receive: Dr Cheques-in-Hand / Cr AR] --> C2[Clear: Dr Bank / Cr Cheques-in-Hand]
    end
```

### 1.1 Grandfathered outgoing cheques

Cheques issued **before** the direct-method cutover posted stage-1 as `Dr AP / Cr
outstanding_cheques_clearing` and created no bank leg. `ChequePostingService.clear_outgoing` detects the
absence of a bank leg (`_has_bank_leg`) and, only for those, runs the legacy stage-2 entry
(`_legacy_clear_outgoing`): `Dr outstanding_cheques_clearing / Cr Bank`. The clearing account is kept on
`TreasuryAccountingConfig` solely for this; it is hidden from the config UI and drops out once no
pre-cutover cheques remain.

---

## 2. Data model

| Model | Key fields |
|---|---|
| **ChequeBook** | `bank_account`, `cheque_book_no`, `prefix`, `first_page_number`/`last_page_number`/`total_pages`, `status` (ACTIVE/CLOSED) |
| **ChequeLeaf** | `cheque_book`, `cheque_page_number`, `numeric_number`, `status` (AVAILABLE/USED/VOID) |
| **Cheque** | `direction` (ISSUED/RECEIVED), `company`, `project`, `cost_center`, `account` (AP or AR), `subsidiary_entity`, `journal_type`, `bank_account`, `cheque_book`/`cheque_leaf`, `cheque_number`, `amount`, `cheque_date`, `status`, `is_post_dated`, operational dates (`presented/deposited/cleared/bounced`), `bounce_reason`/`bounce_note`, `posted_journal_id` (stage-1), `clearing_journal_entry` (stage-2), `bounce_fee_txn` |
| **DepositSlip / DepositSlipItem** | batch received cheques for deposit |
| **ChequeStatusHistory** | transition audit (`acted_by` nullable + `acted_by_name`) |
| **ChequePrintTemplate** | per-`(company, bank)` overlay layout: `name`, `page_width_mm`/`page_height_mm` (default 203×95), `calibration_offset_x`/`_y` (mm printer nudge), `fields` (JSON per-field `{x_mm, y_mm, font_size, align, enabled}`), `crossing_text`, `is_default` (one per scope, enforced in `save`), `is_active` |
| **ChequePrintLog** | one row per (re)print: `cheque`, `template`, `printed_by`/`printed_by_name`, `is_reprint`, `reason`, `calibration_used` (snapshot). Drives `Cheque.print_count` |

`Cheque` also carries `print_count` (incremented per render). Default field coordinates live in
`DEFAULT_CHEQUE_FIELDS` (mm from top-left) and seed `ChequePrintTemplate.fields` on first save.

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
    Pay->>GL: post → Dr AP / Cr Bank + WITHDRAWAL bank txn (direct method)
    Note over Chq: cheque.posted_journal_id = payment entry
    Chq->>GL: clear → status only, no GL (bank txn matched by reconciliation)
```

- **Payment by cheque:** the payment posts `Dr AP / Cr Bank` and its cash-leg `BankTransaction` at
  post — identical to a bank transfer (direct method). The cheque's `clear` posts **no** GL; the
  uncleared cheque is an outstanding-cheque reconciling item until it matches the statement.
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

## 8. Cheque printing (overlay onto pre-printed stock)

The bank issues pre-printed cheque leaves (background art + MICR line already on the paper). The system
prints **only the variable fields** — date, payee, amount in words/figures, A/C-payee crossing, optional
signatory/memo — at exact millimetre coordinates, so the overlay lands inside the pre-printed boxes. This
is the industry-standard approach: no attempt to reproduce the cheque face, only fill it.

Source: [`utils/cheque_print_service.py`](../../../accounting/cheque_management/utils/cheque_print_service.py),
[`utils/amount_to_words.py`](../../../accounting/cheque_management/utils/amount_to_words.py),
[`views/cheque_print_template_viewset.py`](../../../accounting/cheque_management/views/cheque_print_template_viewset.py).

### 8.1 Coordinate model & calibration

A `ChequePrintTemplate` is scoped to `(company, bank)`. Each field carries `x_mm`/`y_mm` (from the
**top-left**), `font_size`, `align`, and `enabled`. At render time the service flips Y to ReportLab's
bottom-left origin (`y = page_h_mm − y_mm`) and adds the template's global `calibration_offset_x/_y` — a
single printer nudge that shifts the whole layout without touching individual coordinates.

`_layout()` merges `DEFAULT_CHEQUE_FIELDS` with the template's stored `fields` (template wins) and keeps any
custom keys the user added. The page is sized to `page_width_mm × page_height_mm` (default 203×95 mm).

**Calibration loop:** `GET cheque-print-template/{id}/test-print` returns a cheque-sized PDF with corner
crop marks, a faint 1-cm grid, and every field filled with sample text. The operator prints it on real
cheque paper, reads the misalignment off the grid, updates `calibration_offset_x/_y`, and repeats until the
overlay lines up.

```mermaid
flowchart LR
    T[Create/Edit template\n field coords + crossing_text] --> TP[test-print\n grid + crop marks + samples]
    TP --> CHK{Aligned on\n real cheque paper?}
    CHK -->|no| NUDGE[Adjust calibration_offset_x/_y]
    NUDGE --> TP
    CHK -->|yes| SD[set-default\n for company+bank]
```

### 8.2 Amount-in-words

`amount_to_words(amount, currency_code)` is currency-aware (BDT→Taka/Paisa, USD→Dollars/Cents, etc. via
`CURRENCY_WORDS`). It splits major/minor units, title-cases via `num2words`, and always appends `" Only"`
— e.g. `Taka One Lakh Twenty Three Thousand Four Hundred Fifty Six Only`. The print service wraps the words
across at most two cheque lines on a word boundary (`_split_words`, ~58 chars) for `amount_words_line1/2`,
and renders figures bracketed (`**123,456.00**`).

### 8.3 Template resolution

`print-preview`, `print`, and `reprint` resolve a template with `_resolve_template()` in this order:

1. explicit `?template=<id>` (must belong to the company), else
2. bank default (`bank=cheque.bank, is_default=True`) → any active bank template, else
3. company default (`is_default=True`) → any active company template.

If none exists the endpoint returns `400 — No cheque print template configured.`

### 8.4 Preview vs. print vs. reprint

```mermaid
sequenceDiagram
    participant UI
    participant V as ChequeViewSet
    participant S as ChequePrintService
    participant DB as ChequePrintLog
    UI->>V: GET print-preview
    V->>S: preview_payload(cheque, template)
    S-->>UI: positioned field JSON (no side effects)
    UI->>V: GET/POST print  (print_count == 0)
    V->>S: render(is_reprint=False)
    S->>DB: ChequePrintLog (is_reprint=False)
    S-->>UI: overlay PDF (print_count → 1)
    UI->>V: POST reprint  (reason REQUIRED)
    V->>S: render(is_reprint=True, reason)
    S->>DB: ChequePrintLog (is_reprint=True, reason)
    S-->>UI: overlay PDF (print_count++)
```

- **`print-preview`** returns the positioned-field JSON for an on-screen render; **no** count increment, **no** log.
- **`print`** is allowed **only while `print_count == 0`**; a second attempt returns `400 — already printed; use reprint`. It increments `print_count` and writes a `ChequePrintLog` with `is_reprint=False`.
- **`reprint`** **requires a non-empty `reason`**, increments `print_count`, and logs `is_reprint=True` with the reason — making over-printing of cheque stock auditable.
- Every render snapshots the calibration offsets used into `ChequePrintLog.calibration_used`. `print-log` lists the full history per cheque.

### 8.5 Print validations

| Rule | Enforced in |
|---|---|
| `print` only when `print_count == 0` | `print_cheque` |
| `reprint` requires a non-empty `reason` | `reprint_cheque` |
| A usable template must resolve (explicit/bank/company) | `_resolve_template` |
| One `is_default` template per `(company, bank)` scope | `ChequePrintTemplate.save` / `set-default` |
| In-use template can't be hard-deleted (deactivate instead) | `delete_template` (`ProtectedError`) |

---

## 9. API ([`views/cheque_viewset.py`](../../../accounting/cheque_management/views/cheque_viewset.py))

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
| GET | `cheque/{id}/print-preview/?template=` | positioned-field JSON; no count/log |
| GET/POST | `cheque/{id}/print/?template=` | overlay PDF; only when `print_count == 0` |
| POST | `cheque/{id}/reprint/` | `{reason*, template}` → overlay PDF (reason required) |
| GET | `cheque/{id}/print-log/` | print/reprint history |
| POST | `deposit-slip/create/` · `deposit-slip/{id}/add-cheques/` | `{company, bank_account, slip_number, deposit_date, cheques:[…]}` |

### Print-template CRUD ([`views/cheque_print_template_viewset.py`](../../../accounting/cheque_management/views/cheque_print_template_viewset.py))

| Method | Path | Body / notes |
|---|---|---|
| GET | `cheque-print-template/fetch/?bank=&is_active=` | company-scoped list |
| GET | `cheque-print-template/{id}/get/` | single template |
| POST | `cheque-print-template/create/` | `{bank, name, page_width_mm, page_height_mm, calibration_offset_x, calibration_offset_y, fields, crossing_text, is_default}` (`company` from scope) |
| PUT/PATCH | `cheque-print-template/{id}/update/` | partial allowed |
| DELETE | `cheque-print-template/{id}/delete/` | 400 if in use → deactivate instead |
| POST | `cheque-print-template/{id}/set-default/` | unsets siblings in same `(company, bank)` scope |
| GET | `cheque-print-template/{id}/test-print/` | calibration PDF (grid + crop marks + samples) |

---

## 10. Audit
`ChequeStatusHistory` per transition; the two journal links (`posted_journal_id`, `clearing_journal_entry`)
and `bounce_fee_txn` make the full cash trail traceable. **`ChequePrintLog`** records every (re)print with
operator, reason, and the calibration offsets used, so re-issued cheque stock is fully traceable. Reversals
never delete history.

## 11. What's NOT built yet
- No automatic stale-cheque expiry job (stale-dated cheques are handled manually via bounce/stop).
- Deposit slips group received cheques but don't yet post a consolidated single clearing entry (each cheque
  clears individually).
- Cheque printing overlays variable fields onto pre-printed stock only — it does **not** generate the cheque
  background or the MICR line (those come from the bank's pre-printed paper).
