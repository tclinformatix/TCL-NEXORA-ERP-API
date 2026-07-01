# Work In Progress (WIP) — subledger, relief, POC recognition & report

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-29
**Module:** `project_management/planning_and_forecasting` · **Feature slug:** `wip`
**Base path:** `/api/project-management/wip/...`
**Companion doc:** [Construction contract & site execution](../construction/README.md)

WIP is the **project-cost ledger** at the heart of construction accounting. It capitalizes
consumption into a WIP asset, relieves it to cost of sales (COGS), revises the estimate three ways,
recognises revenue over time, and produces the **WIP report** that tells you — for any contract —
how much you've earned, spent, billed, and whether you're over- or under-billed.

WIP was **relocated** out of `inventory_management/work_in_progress/` into Planning & Forecasting
(Phase 11, chunk B1) so it sits alongside construction contract cost control, and then **completed**
with relief (F1), POC recognition (F2), the three estimate methods (G1) and the report (G2).

---

## 1. The WIP lifecycle at a glance

```mermaid
flowchart LR
    subgraph In["Cost in (capitalize)"]
        MI["Material Issue<br/>(project-tagged)"] -->|"Dr WIP / Cr Inventory"| WB
        RA["Subcontractor RA bill"] -->|"Dr WIP / Cr AP"| WB
    end
    WB[("WIPBalance<br/>capitalized − relieved<br/>= outstanding")]
    subgraph Out["Cost out (relieve to COGS)"]
        WB -->|"Dr COGS / Cr WIP"| REL["WIPReliefDocument (F1)<br/>explicit / milestone / completion"]
        WB -->|"Dr COGS / Cr WIP"| POC["RevenueRecognitionRun (F2)<br/>automatic, % of cost"]
    end
    subgraph Est["Revised estimate (G1)"]
        RFC["RollingForecast<br/>%-complete / units / cost-to-finish"]
    end
    WB --> RPT["WIP report (G2)"]
    RFC --> RPT
    POC -.->|unbilled / deferred GL| RPT
```

Each `WIPEntry` is one signed cost movement (+capitalize / −relieve) tied to a source document;
`WIPBalance` is the running total per `(project, cost_center, item_category)`. The GL is always
posted by the document's own journal service through `PostingEngine` — **the WIP service maintains
only the subledger, never the ledger.**

---

## 2. Subledger models (`models/wip.py`)

| Model | Field | Meaning |
|---|---|---|
| **`WIPEntry`** | `company`, `project`, `cost_center`, `item_category` | the analysis dimensions |
| | `direction` | `CAPITALIZE` (+, Dr WIP) or `RELIEVE` (−, Cr WIP) |
| | `amount_base` | signed base-currency value of the movement |
| | `entry_date`, `status` | `CAPITALIZED` / `RELIEVED` / `REVERSED` |
| | `source_content_type` + `source_object_id` | generic link to the source (material issue, relief doc, POC run) |
| | `journal_entry` | the GL entry that posted this movement |
| **`WIPBalance`** | `capitalized_base`, `relieved_base` | running totals (capitalized only ever grows; relieved grows on relief) |
| | `outstanding_base` *(property)* | `capitalized − relieved` = WIP still on the balance sheet |
| | unique `(project, cost_center, item_category)` | one balance row per dimension (`uniq_pf_wip_balance_dimension`) |
| **`WIPReliefDocument`** | `project`, `contract`, `trigger` (`manual`/`milestone`/`completion`/`poc`) | an approvable WIP→COGS transfer |
| | `relief_no`, `relief_date`, `total_amount_base`, `status` (`draft → submitted → approved → reversed`/`rejected`) | document header |
| | `journal_entry`, `source_content_type`+`source_object_id` | GL link; set when a POC run drives it |
| **`WIPReliefLine`** | `cost_center`, `item_category`, `amount_base` | one relief amount against a `WIPBalance` dimension |

---

## 3. Subledger service — `wip_feature/utils/wip_posting_service.py`

`WIPPostingService` is **subledger-only** (single GL truth = `PostingEngine` via the document's
journal service):

- **`is_wip_line(issue, category)`** — the classifier shared with the material-issue journal service:
  a consumption line capitalizes into WIP when the document is **project-tagged** *and* the item
  category has a `wip_account`; otherwise it expenses straight to COGS. Keeps the GL split and the
  subledger split in lock-step.
- **`capitalize(issue, journal_entry, employee)`** — one `CAPITALIZE` `WIPEntry` per WIP category +
  bumps `WIPBalance.capitalized_base` (the material-issue feeder, B1).
- **`reverse_capitalization(issue)`** — unwinds capitalization (entries → `REVERSED`, balance down).
- **`relieve(doc, journal_entry, employee)`** — one `RELIEVE` `WIPEntry` per relief line + bumps
  `relieved_base`, **guarding each line against `outstanding_base`** (`select_for_update`) so you can
  never relieve more than is capitalized.
- **`reverse_relief(doc)`** — flips the relief entries `REVERSED` and restores the balances.

```mermaid
flowchart TD
    cap["capitalize()"] -->|"+amount"| bal[("WIPBalance.capitalized_base")]
    rel["relieve()"] -->|"guard ≤ outstanding<br/>+amount"| bal2[("WIPBalance.relieved_base")]
    bal --> out["outstanding = capitalized − relieved"]
    bal2 --> out
```

---

## 4. WIP relief document (F1)

`wip_feature/utils/{wip_relief_utils,wip_relief_posting_service}.py` · routes under `/wip/...`.

Capitalized WIP must eventually become COGS. F1 makes that an **explicit, approvable** cost
transfer; the F2 POC run reuses the *same* relief path (no parallel posting route).

**`WIPReliefPostingService.post_relief_journal(doc)`** posts, per line (cost-center = line's or the
contract's), via `PostingEngine` on the GENERAL `revenue_recognition_journal`:

```
Dr  COGS / contract cost   (ItemCategory.cogs_account → else config.cogs_account)
    Cr  WIP control        (ItemCategory.wip_account  → else config.wip_control_account)
```

Reversal posts the **mirror** entry (`Dr WIP / Cr COGS`) with a distinct `external_id` (`REV-<id>`) —
because entries stay `SUBMITTED` (house convention), reversal can't use `PostingEngine.reverse_entry`
(which needs `POSTED`).

**Lifecycle (`WIPReliefUtils`):** `create-relief` (+ lines, total) → `submit-relief` → signatory
(`wipreliefdocument`) → `post_relief_approval` (posts GL via the service + `WIPPostingService.relieve`
+ links the entry) → `approved`. `reverse-relief` posts the mirror + `reverse_relief` + `reversed`.

```mermaid
stateDiagram-v2
    [*] --> draft: create-relief
    draft --> submitted: submit-relief (signatory)
    submitted --> approved: post_relief_approval (Dr COGS / Cr WIP + subledger)
    submitted --> rejected: post_relief_rejection
    approved --> reversed: reverse-relief (mirror entry + restore balance)
```

---

## 5. POC revenue recognition (F2)

`construction_billing/{revenue_recognition_utils,revenue_recognition_posting_service}.py` · slug
`construction-billing` · base `/construction/revenue-recognition/...`. Engine:
`engine_core/construction/poc.py`.

Construction revenue is recognised **over time** (IFRS 15), not only when billed. Billing (the IPC,
E2) already credits Revenue for what was billed; the POC run posts only the **reconciling adjustment**
so revenue-in-GL trends to the recognised-to-date figure, parking the difference as a contract asset
or liability.

### Model — `RevenueRecognitionRun` (key fields)

`contract`/`project`, `run_no`, `method` (`cost_to_cost`/`measured`/`manual`), `as_of_date`,
`percent_complete`, snapshots (`contract_value_snapshot`, `estimated_cost_snapshot`,
`cost_incurred_to_date`), `recognised_revenue_to_date`/`recognised_cost_to_date`,
`period_revenue`/`period_cost`, `billed_to_date`, `unbilled_amount`/`deferred_amount`, `status`
(`draft → posted → reversed`), `journal_entry`, `wip_relief` FK.

### Engine — `compute_poc(...)`

```
% complete = cost_incurred ÷ estimated_cost      (cost-to-cost, default)   or a measured/manual override (clamped 0–100)
earned revenue        = % × contract value
net position          = earned − billed-to-date
  net > 0 → unbilled receivable (contract asset)   ;   net < 0 → deferred revenue (contract liability)
```

It returns **signed cumulative-vs-prior deltas** (`d_unbilled`, `d_deferred`, `revenue_adjustment`)
that self-balance, so a swing from under- to over-billed posts correctly in one entry.

### Posting — `RevenueRecognitionPostingService`

```
recognised > billed (underbilled):   Dr  Unbilled Receivable   Cr  Revenue
billed > recognised (overbilled):    Dr  Revenue               Cr  Deferred Revenue
```

### Critical functions (`RevenueRecognitionUtils`)

- inputs: `cost_incurred` = Σ `WIPBalance.capitalized_base` for the project; `billed_to_date` = Σ
  certified IPC revenue (gross + escalation); `estimated_cost` = payload override else latest
  `RollingForecast.eac_base`. Prior cumulative comes from the last **posted** run.
- `preview` (compute, no persist) → `run` (draft snapshot) → `post` (GL + auto WIP relief) →
  `reverse`.
- `post` re-computes on fresh data, then **relieves the period cost across the project's outstanding
  WIP balances (FIFO) via the F1 path** (single cost truth), then posts the revenue reconciliation.
- `reverse` mirrors both the revenue entry and the WIP relief.

```mermaid
stateDiagram-v2
    [*] --> draft: create-run (or preview)
    draft --> posted: post-run (WIP relief + revenue reconciliation)
    posted --> reversed: reverse-run (mirror both)
```

---

## 6. Revised-estimate methods (G1)

`engine_core/wip/methods.py` · persisted on `RollingForecast` via `RollingForecastUtils.recompute`
(`POST /budget-planning/rolling-forecast/recompute` with `method` = one below).

`revised_estimate(method, ...)` derives a **revised total estimated cost (EAC)** + ETC + % complete
from actual cost to date. Inputs are guarded (range / divide-by-zero — the "entering figures
incorrectly" WIP pitfall) and the extra inputs are stored on the forecast row.

| `method` | Formula | Inputs |
|---|---|---|
| `percent_complete` | `EAC = actual ÷ (estimated% ÷ 100)` ; `ETC = EAC − actual` | `estimated_percent_complete` (0–100) |
| `units_complete` | `% = units_completed ÷ units_budgeted` (Σ WorkMeasurement cum qty ÷ Σ BOQ qty) ; `EAC = actual ÷ %` | `units_completed`, `units_budgeted` |
| `cost_to_finish` | `EAC = actual + estimate_to_finish` ; `% = actual ÷ EAC` | `estimate_to_finish` (ETC) |

The authoritative **% work complete** for over/under-billing (G2) is *actual cost ÷ revised
estimated cost* (`actual_base ÷ eac_base`).

---

## 7. WIP report (G2)

`engine_core/wip/report.py` (pure `build_wip_report`) + `WIPReportUtils.wip_report` ·
`GET /api/project-management/wip/wip-report?contract=<id>` (or `project_code=<code>`). Audited as
`GENERATE` (the "run regularly" guidance).

| Report field | Source |
|---|---|
| `total_contract_value` | `Contract.contract_value` (incl. approved VOs) |
| `revenue_received_to_date` | Σ posted `client_receipt.amount` on the contract's IPCs |
| `original_estimated_cost` | latest `RollingForecast.bac_base` (else baseline `BudgetVersion` total) |
| `amount_billed_to_date` | Σ certified IPC revenue (gross + escalation); net certified in `meta` |
| `revised_estimated_cost` | latest `RollingForecast.eac_base` (a G1 method or EVM/CPI) |
| `percent_complete` | total costs to date ÷ revised estimated cost (cost method) |
| `total_costs_to_date` | Σ `WIPBalance.capitalized_base` for the project (incurred to date) |
| `committed_costs` | open-PO commitments **+** awarded subcontract packages + issued work orders |
| `earned_revenue` | % complete × contract value |
| `over_under_billed` | earned − billed (**signed**: + underbilled / − overbilled) |
| `underbilled_unbilled_receivable` / `overbilled_deferred_revenue` | the split, by sign |
| `estimated_gross_profit` / `gross_profit_to_date` | contract value − revised cost / earned − costs |
| `wip_outstanding` / `wip_relieved` | the subledger position |
| `gl_reconciliation` | the last posted POC run's `unbilled_amount` / `deferred_amount` — ties the report to the F2 GL |

### The six WIP pitfalls — how each is handled

| Pitfall | Mitigation |
|---|---|
| Not tracking committed costs | `committed_costs` = open POs + awarded subcontract packages + issued WOs |
| Entering figures incorrectly | G1 engine clamps %/units, guards divide-by-zero; serializers range-check |
| Not running regularly | WIP report is a read endpoint, audited each run as `GENERATE` (Celery-materialisable) |
| Overbilling treated as profit | overbilled surfaces as **deferred revenue** (a liability), never income |
| Not linking WIP to P&L | over/under-billing reconciles to the F2 GL unbilled/deferred balances (`gl_reconciliation`) |
| Delayed expense tracking | costs-to-date come from the **live** `WIPBalance`, refreshed via `sync_actuals` |

---

## 8. Read & analytics surfaces

`WIPReportUtils` also serves the relocated subledger surfaces: `fetch-balances`, `fetch-ledger`,
`analytics` (summary + by_project / by_category / by_status + a monthly capitalized-vs-relieved
trend). Relief endpoints on the same `WIPViewSet`: `create-relief`, `submit-relief`, `reverse-relief`,
`get-relief`, `fetch-reliefs`, history + model-history.

## 9. Tests

`tests/project_management/planning_and_forecasting/`: `test_wip_relief` (3 — balanced Dr COGS/Cr WIP,
over-relief guard, reversal), `test_revenue_recognition` (3 — underbilled, overbilled, reversal),
`test_wip_methods` (6 — the three formulas + guards), `test_wip_report` (3 — field assembly +
GL reconciliation, underbilled, overbilled). GL tests assert balanced entries + the `doc_no`
convention. A full worked example tying WIP to billing and the report is in the
[construction README §14](../construction/README.md#14-real-world-worked-example).
