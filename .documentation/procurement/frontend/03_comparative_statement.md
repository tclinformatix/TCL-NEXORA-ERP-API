# 03 · Comparative Statement — Frontend Guide

> Backend reference: [`../quotation/rfq_quotation_comparison_workflow.md`](../quotation/rfq_quotation_comparison_workflow.md).
> Read [`00_foundation.md`](00_foundation.md) first.

**Status in HRM site:** ✅ built — `comparative-statement/` (list + `[id]` detail with grid).

---

## 1. Overview & where it fits

The decision screen of Flow B: rank supplier quotations for a PUBLISHED RFQ side-by-side, award each
line to a winning quotation line, then submit → approve. **Approval generates the PO(s)** grouped by
winning supplier.

```mermaid
flowchart LR
    SQ[Submitted Quotations] --> CS[CS DRAFT]
    CS -->|award each line| AW[ComparisonLineAward]
    AW -->|submit| PA[PENDING_APPROVAL]
    PA -->|approve / signatory| AP[APPROVED]
    AP -->|_generate_pos_from_cs| PO[Purchase Order(s)]
```

**Placement:** Tier A — `Procurement Management → Comparative Statement`. This **is** a signatory
approval document.

---

## 2. Prerequisites

| Bucket | What must exist | Surfaced as |
|--------|-----------------|-------------|
| Upstream | A **PUBLISHED** RFQ with ≥1 **SUBMITTED** supplier quotation | CS create picker |
| State | All RFQ lines must be awarded before approve | approve gate |
| Config | Signatory engine row for CS per company | submit pre-flight |
| Permissions | `view`/`create`/`submit`/`approve`/`reject` | button gating |

---

## 3. What runs underneath

- `create_comparison`: requires RFQ PUBLISHED, snapshots `compared_quotations`, seeds one
  `ComparisonLineAward` per RFQ line.
- `award-line` / `award-all-to-supplier`: set the winning quotation line(s).
- `submit` → `PENDING_APPROVAL`; signatory engine → `approve`/`reject`.
- **On approve** → `_generate_pos_from_cs`: new DRAFT PO per supplier (Flow 2) or supplier assigned to
  the existing PO (Flow 3); awarded prices copied, `source_rfq`/`source_comparison_award` stamped.

---

## 4. Variable glossary

`comparison_no`, `rfq`, `compared_quotations[]`, `comparison_status`/`status_display`,
`rejection_reason`, `approved_by`/`approved_at`, `signatory_details`, `signatory_history`,
`can_submit`. **Grid:** per RFQ line (`rfq_line_item.line_no`, item, qty) × supplier columns
(unit_price, line_total, lead time), with the awarded cell flagged (`awarded_quotation_line`).

---

## 5. Status machine & buttons

`DRAFT → PENDING_APPROVAL → APPROVED` (+ `REJECTED`, `CANCELLED`); `re-draft` returns
`PENDING_APPROVAL → DRAFT`.

| Action | DRAFT | PENDING_APPROVAL | APPROVED | REJECTED |
|--------|:-----:|:----------------:|:--------:|:--------:|
| Award / re-award lines | ✅ | — | — | — |
| Submit | ✅ (all awarded) | — | — | — |
| Approve / Reject | — | (signatory UI / action) | — | — |
| Re-draft | — | ✅ | — | — |
| Cancel | ✅ | — | — | — |
| View grid / history | ✅ | ✅ | ✅ | ✅ |

Submit must be blocked until every line has an award (server returns the unawarded line numbers).

---

## 6. Screens to build (already built — see §9)

- **List:** filters + table (`useComparativeStatementTableConfig`).
- **Detail** (`[id]/page.jsx`): the **comparison grid** (`ComparisonGridTable`), award controls,
  submit action (`can_submit && can.submit`, line ~247), `SignatoryCard` (line ~480), history.
- **Create modal** (`CreateComparativeStatementModal`): pick PUBLISHED RFQ.

---

## 7. API contracts

| Method | Path | Purpose |
|--------|------|---------|
| GET | `rfq/comparisons/fetch/`, `{id}/detail/` | list + grid |
| POST | `rfq/comparisons/create/` | build CS |
| POST | `rfq/comparisons/{id}/award-line/` | `AwardLineInput` |
| POST | `rfq/comparisons/{id}/award-all-to-supplier/` | `AwardAllInput` |
| POST | `rfq/comparisons/{id}/{submit,approve,reject,re-draft,cancel}/` | lifecycle (`reject` body `{rejection_reason}`) |
| GET | `reports/comparative-statement-export/` | export CS report |

```ts
interface AwardLineInput { rfq_line_item_id: string; awarded_quotation_line_id: string }
interface AwardAllInput { supplier_id: string }
interface RejectCSInput { rejection_reason: string }
```

---

## 8. Workflow mermaid

```mermaid
sequenceDiagram
    actor Buyer
    Buyer->>API: create CS (from PUBLISHED RFQ)
    Buyer->>API: award-line / award-all-to-supplier (every line)
    Buyer->>API: submit (→ PENDING_APPROVAL)
    Note over API: signatory engine approves
    API->>API: _generate_pos_from_cs → PO(s)
    Buyer->>API: open generated PO (doc 04)
```

---

## 9. Existing implementation & anomaly audit

CS detail correctly renders the grid, uses `status_display`, gates submit on `can_submit`, and shows
`SignatoryCard` (it **is** an approval document — correct). Findings:

1. **🟢 Post-approval PO link.** Approval returns `generated_purchase_orders[]`. **Fix/verify:** after a
   successful approve, surface those PO numbers and deep-link to doc 04 (`/procurement-management/
   purchase-order/{id}`) so the buyer doesn't have to hunt for the generated PO.
2. **🟡 Award completeness UX.** Disable Submit until every RFQ line shows an award in the grid; on the
   server's "unawarded line numbers" error, highlight those rows rather than a generic toast.
3. **🟡 Split-award expectation.** When awards span multiple suppliers, approval creates multiple POs
   (Flow 2) or assigns the first to the existing PO + new POs for the rest (Flow 3). Communicate
   "N POs will be created" before submit so the result isn't surprising.
4. **🟡 Re-draft visibility.** `re-draft` (PENDING_APPROVAL → DRAFT) exists in the backend; ensure a
   button is wired so a buyer can pull a CS back to fix awards without rejecting it.
