# Electronic Banking — Workflow

**Last reviewed:** 2026-06-09 · branch `farhan_procurement_management`
**Apps touched:** `accounting.electronic_banking`, `accounting.payment_management`.

> _As a payments officer, I want to bundle approved payments into a bank file (ACH/RTGS/BEFTN/SWIFT/Wire),
> transmit it, and confirm settlement — so disbursements leave the bank in one controlled batch._

---

## 1. State machine
```
GENERATED ─transmit─► TRANSMITTED ─acknowledge─► ACKED ─settle─► SETTLED
     │                      └────────────────────settle──────────►│
     └── reject ──► REJECTED
```
```mermaid
stateDiagram-v2
    [*] --> GENERATED: generate (build file from payments)
    GENERATED --> TRANSMITTED: transmit
    TRANSMITTED --> ACKED: acknowledge
    TRANSMITTED --> SETTLED: settle
    ACKED --> SETTLED: settle (auto-release + post payments)
    GENERATED --> REJECTED: reject
```

## 2. Flow
```mermaid
flowchart LR
    PAY[Approved/Released Payments] --> GEN[generate\n EFTInstruction + file]
    GEN --> TX[transmit]
    TX --> ACK[acknowledge]
    ACK --> SET[settle\n release + post each payment]
    SET --> GL[(Payment GL posts)]
```

## 3. Accounting
None of its own — settlement drives each linked `Payment` through `release` → `post`, whose journal is the
payment's normal disbursement entry (see [payments doc](../payments/payment_workflow.md)). The
`settlement_ref` links the batch to bank reconciliation.

## 4. File formats
`NACHA` / `BEFTN_CSV` → header/detail/trailer CSV; `MT103` → SWIFT message blocks. Built in
[`eft_service.py`](../../../accounting/electronic_banking/utils/eft_service.py); content stored on
`EFTInstruction.generated_content`.

## 5. Data model
`EFTInstruction` (`file_ref`, `channel`, `file_format`, `status`, `generated_content`, `settlement_ref`,
`total_amount`, `item_count`) · `EFTInstructionItem` (`payment`, `amount`).
Source: [`electronic_banking/models.py`](../../../accounting/electronic_banking/models.py).

## 6. API ([`eft_viewset.py`](../../../accounting/electronic_banking/views/eft_viewset.py))
`eft/`: `fetch`, `{id}/get`, `generate` `{bank_account, channel, file_format, payments[]}`,
`{id}/transmit`, `{id}/acknowledge`, `{id}/settle` `{settlement_ref}`, `{id}/reject`.

## 7. What's NOT built yet
- True bank-spec NACHA/ISO20022 pain.001 file layouts (the generated content is a readable
  CSV/MT103 approximation); plug a real formatter into `_build_file`.
- Inbound payment-status (pain.002) auto-import; settlement is recorded manually.
