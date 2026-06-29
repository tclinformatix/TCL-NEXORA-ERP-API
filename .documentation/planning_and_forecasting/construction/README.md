# Construction Contract, Site Execution & WIP (Phase 11)

**Last reviewed:** 2026-06-29
**Module path:** `project_management/planning_and_forecasting/` (construction sub-features + relocated WIP)
**Base path:** `/api/project-management/construction/...` and `/api/project-management/wip/...`

> _As a construction/EPC delivery business I want contract administration, BOQ-quantity progress,
> client billing (IPC), subcontractor billing (RA bills on the existing AP rails), variation
> orders, site execution (DPR, equipment, reconciliation, productivity), a WIP cost ledger, and a
> WIP report (revised estimate, % complete, over/under-billing) — so the planning module is
> purpose-built for construction and my WIP reconciles to the P&L._

Phase 11 makes Planning & Forecasting construction-aware. It builds **on top of** the generic
Phase 1–4 engines and **integrates with** (never forks) the existing BOQ, requisition, procurement
(AP), accounting (GL/payment/receipt) and inventory modules. The standalone WIP subledger that used
to live in `inventory_management/work_in_progress/` is **relocated here** and completed with the
WIP relief, POC revenue recognition, and WIP-report capabilities.

See the SDD: [`.claude/planning_and_forecasting/PHASE_11_construction_contract_and_site_execution.md`](../../../.claude/planning_and_forecasting/PHASE_11_construction_contract_and_site_execution.md).

## Build status (chunked)

| Group | Chunk | Scope | Status |
|---|---|---|---|
| A | A1 | Scaffold + additive enums + GL config (`ConstructionAccountingConfig`) | ✅ Done |
| B | B1/B2 | Relocate WIP subledger from inventory; rewire material-issue | ✅ Done |
| C | C1 | `Contract` + `ContractMilestone` + signatory | ✅ Done |
| D | D1 | `WorkMeasurement` + physical EVM (BillingMeasurement deferred to E2/I2) | ✅ Done |
| E | E1 | Contract finance models (retention/advance/escalation) | ✅ Done |
| E | E2 | `InterimPaymentCertificate` + IPC posting (incl. client-withheld tax leg) + real `Receipt` creation | ✅ Done |
| F | F1 | `WIPReliefDocument` + relief posting (Dr COGS / Cr WIP) + signatory | ✅ Done |
| F | F2 | POC revenue recognition + automated WIP relief (unbilled/deferred) | ✅ Done |
| G | G1 | WIP revised-estimate methods (%-complete / units / cost-to-finish) — see [wip/README.md](../wip/README.md) | ✅ Done |
| G | G2 | WIP report (contract value, billed, revised estimate, % complete, over/under-billing) — see [wip/README.md](../wip/README.md) | ✅ Done |
| H | H1 | `VariationOrder` + lines — revises contract value + BOQ via signatory | ✅ Done |
| I | I1 | Subcontract packages, BOQ lines, work orders, material-to-SC (commitment spine) | ✅ Done |
| I | I2 | `SubcontractorRABill` + hybrid AP adapter (Dr WIP / Cr AP) + payment | ✅ Done |
| J | J1/J2 | Site execution: material reconciliation, equipment logs, DPR + lines, productivity norms | ✅ Done |
| K | K1 | Documentation & tracker reconciliation (SDD + material-lifecycle + integration maps) | ✅ Done |

---

## A1 — Foundations & GL configuration

### `ConstructionAccountingConfig` (`models/construction_config.py`, migration `0040`)

One-per-company mapping of the GL accounts + journals the Phase 11 posting rails use. Mirrors
`procurement.ProcurementAccountingConfig` / `accounting.CompanyAccountingConfig`: it holds **no
balances**, only FKs to the `accounting.Account` / `accounting.Journal` masters that `PostingEngine`
posts through. Per-`ItemCategory` `wip_account`/`cogs_account` still win for material-issue
capitalization; these company-level accounts are the controls/fallbacks and the home for the
billing-specific accounts.

| Account field | Used by | GL role |
|---|---|---|
| `ar_account` | IPC certify | Dr Accounts Receivable (ASSET) |
| `revenue_account` | IPC / POC recognition | Cr Contract Revenue (INCOME) |
| `retention_receivable_account` | IPC | client-withheld retention (ASSET), released per trigger |
| `advance_received_account` | IPC | client mobilization advance (LIABILITY), recovered across IPCs |
| `ait_receivable_account` | IPC certify | client-withheld tax at source / advance income tax (ASSET), claimable |
| `unbilled_receivable_account` | POC recognition | recognised > billed → contract asset (ASSET) — underbilled |
| `deferred_revenue_account` | POC recognition | billed > recognised → contract liability (LIABILITY) — overbilled |
| `wip_control_account` | WIP capitalize/relief | WIP control (ASSET); fallback + subcontract WIP debit |
| `cogs_account` | WIP relief | Dr contract cost / COGS (EXPENSE); fallback to category cogs |
| `ap_control_account` | RA bill certify | Accounts Payable control (LIABILITY) credited with the net payable |
| `material_recovery_account` | RA bill certify | our material issued to the SC, recovered (ASSET clearing; falls back to WIP control) |
| `retention_payable_account` | RA bill certify | retention withheld from subcontractor (LIABILITY) |
| `advance_recovery_account` | RA bill certify | subcontractor advance / recovery clearing (ASSET) |
| `ait_payable_account` | RA bill certify | withholding tax payable (LIABILITY) |
| `vat_account` | IPC / RA bill | VAT leg |
| `ipc_journal` / `ra_bill_journal` / `revenue_recognition_journal` | posting | SALES / PURCHASE / GENERAL journals for auto-entries |

> **Over/under-billing → P&L linkage (the user's pitfall #5):** overbilling is **deferred revenue**
> (a liability, *not* profit); underbilling is an **unbilled receivable** (a contract asset). POC
> recognition (F2) posts these so the WIP report (G2) reconciles to the balance sheet & P&L.

### Additive enum changes (no schema break)

- `BudgetActualLink.ACTUAL_SOURCE_CHOICES` += `subcontract_ra` (certified RA bill actual) and
  `wip_relief` (WIP→COGS / POC recognition) — so subcontract & recognised cost roll into Phase 3
  budget variance.
- `procurement.ProcurementTransactionLog.TransactionType` += `SUBCONTRACT_RA_POSTED` /
  `SUBCONTRACT_RA_PAID` / `SUBCONTRACT_RA_REVERSED` — so subcontract payables appear in the same
  procurement/AP transaction ledger as material vendor bills (carried on `metadata`).

### Engine packages

`engine_core/construction/` (IPC/RA/escalation/retention/physical-EVM math) and `engine_core/wip/`
(revised-estimate methods + WIP-report assembly) — pure functions, no I/O; callers persist results.

### Migrations
`planning_and_forecasting/0040_alter_budgetactuallink_actual_source_and_more` (config + enum),
`procurement/0019_alter_procurementtransactionlog_transaction_type`.

---

## B — WIP subledger relocation (inventory → planning)

The standalone `inventory_management/work_in_progress` app was **removed** and its subledger
relocated into Planning & Forecasting unchanged in behaviour:

| Was | Now |
|---|---|
| `inventory_management/work_in_progress/models.py` | `planning_and_forecasting/models/wip.py` (`WIPEntry`, `WIPBalance`, `WIPEntryStatus`) |
| `…/utils/wip_posting_service.py` | `planning_and_forecasting/wip_feature/utils/wip_posting_service.py` (`WIPPostingService`) |
| `…/utils/wip_report_utils.py` | `planning_and_forecasting/wip_feature/utils/wip_report_utils.py` (`WIPReportUtils`) |
| `…/views/wip_views.py` | `planning_and_forecasting/wip_feature/views.py` (`WIPViewSet`) |
| `…/serializers.py` | `planning_and_forecasting/serializers/wip_serializer.py` |
| `/inventory-management/wip/*` | `/api/project-management/wip/*` (slug `wip`, `@require_hrm_permission`) |

- **Material-issue coupling preserved (sanctioned inward call):** `material_issue_service.py` and
  `material_issue_journal_service.py` now import `WIPPostingService` from planning. Capitalize-at-issue
  (`Dr WIP / Cr Inventory` for project-tagged consumption) and reversal symmetry are unchanged —
  verified by `TestWIPCapitalization` (2/2 green) against the relocated module.
- `ItemCategory.wip_account` stays on inventory (GL config the classifier still reads).
- **Relocation migration** `planning_and_forecasting/0041_wipbalance_wipentry`: creates the planning
  WIP tables, copies any existing rows column-for-column from the legacy tables, and drops them
  (guarded by `to_regclass`, so it's a no-op on a fresh DB). `uniq_pf_wip_balance_dimension`
  constraint renamed to avoid a Postgres name collision during the cutover.
- Endpoints: `GET wip/fetch-balances`, `wip/fetch-ledger`, `wip/analytics` (the full construction
  **WIP report** is added in G2).

---

## C1 — Contract administration

**Feature slug:** `construction-contract` · **Base path:** `/api/project-management/construction/contracts/...`

| Model (`models/construction_contract.py`, migration `0042`) | Purpose |
|---|---|
| `Contract` | Client-facing main contract: `contract_type` (lump_sum / item_rate / cost_plus / epc / percentage_rate), `contract_value` + `original_value`, currency, and finance terms (`retention_pct`, `retention_cap_pct`, `mobilization_advance_pct`, `advance_recovery_pct`, `has_escalation`, `escalation_formula`, `defect_liability_days`). Status `draft → submitted → active → on_hold/completed/closed/terminated` (`rejected` back to draft). Unique `(company, contract_no)`. |
| `ContractMilestone` | Payment/contractual milestone; optional link to Phase 1 `Milestone`; `trigger` (date / physical_pct / deliverable / manual); status `pending → achieved → certified → paid`. |

**Lifecycle / signatory:** `submit-contract` registers the `Contract` content type with the generic
signatory engine (`create_approvals_for_task`). On final approval the engine calls
`ContractUtils.post_contract_approval` (→ `active`, snapshots `original_value`); on rejection
`post_contract_rejection` (→ `rejected`). Both branches are registered in
`system_manager/signatory_layer/erp_signatory_approval/utils.py` (constant `CONTRACT='contract'`).

**APIs:** `fetch-contracts`, `get-contract`, `create-contract`, `update-contract` (draft/rejected
only), `delete-contract`, `submit-contract`, `get-contract-history`, `get-contract-model-history`;
milestones under `construction/contract-milestones/*`. All writes audited via `AuditLogMixin`;
`@require_hrm_permission('construction-contract', …)` + company scope on every action.

**Validation:** percentages bounded 0–100 and non-negative value (guards the "incorrect figures"
WIP pitfall at the source).

---

## D1 — Work measurement & physical EVM

**Feature slug:** `construction-site` · **Base path:** `/api/project-management/construction/measurements/...`

| Model (`models/construction_site.py`, migration `0043`) | Purpose |
|---|---|
| `WorkMeasurement` | Measured BOQ quantity executed against a `boq_management.BOQHeaderLineItem` (and optionally a `ScheduleTask`). Tracks `previous_cum_qty`, `current_qty`, `cumulative_qty`, `rate_snapshot`, `measured_value`; `is_joint_measurement`; status `draft → submitted → verified → billed`. |

> `BillingMeasurement` (the measurement↔bill link) is built in **E2** with the IPC FK and extended
> in **I2** with the RA-bill FK — it has no meaning until a bill exists.

**Engine** (`engine_core/construction/physical_evm.py`, pure functions):
- `physical_progress_pct(cum_qty, boq_qty)` = cum ÷ BOQ qty × 100 (capped at 100% unless a VO raised the BOQ qty).
- `physical_earned_value(cum_qty, rate)` = cum × rate.
- `aggregate_physical_evm(lines)` → per-line breakdown + project totals (earned value, weighted overall %).

**Business rules:**
- **Over-measurement guard:** `cumulative_qty ≤ BOQ quantity` on create/update — blocked with a message
  pointing to a variation order (the VO raises `BOQHeaderLineItem.quantity` in H1, which lifts the cap).
- **Verify** (joint measurement) sets `verified_by`/`verified_at` and **writes physical progress back to
  Phase 1 `TaskProgressLog`** (`update_or_create` on `(task, log_date)` with the task's BOQ-quantity %).
- `cumulative_qty` is derived (`previous max cumulative + current_qty`); `rate_snapshot` taken from the BOQ line; `measured_value = current_qty × rate_snapshot`.

**APIs:** `fetch-measurements`, `get-measurement`, `create-measurement`, `update-measurement`
(draft only), `delete-measurement` (draft only), `verify-measurement`, `physical-progress`
(`?project_code=` → BOQ-quantity % + physical EV), `get-measurement-history`,
`get-measurement-model-history`. All writes audited; `@require_hrm_permission('construction-site', …)`.

---

## E1 — Contract finance (retention, advance, escalation)

**Feature slug:** `construction-billing` · **Base path:** `/api/project-management/construction/...`

| Model (`models/construction_finance.py`, migration `0044`) | Purpose |
|---|---|
| `RetentionLedger` | Retention held/released per bill (`bill_type` ipc/ra, `bill_ref`, held/released/balance, `release_trigger`). Written by IPC (E2) / RA (I2) posting. |
| `AdvancePayment` | Mobilization/material/plant advance; tracks `recovery_pct` + outstanding `balance`; status outstanding → partially_recovered → recovered. |
| `AdvanceRecoverySchedule` | Per-bill recovery of an advance. |
| `PriceEscalation` | Formula-based escalation for a period: `base_indices`/`current_indices` JSON, computed `escalation_factor`, `applicable_value`, `escalation_amount`. |

> `package` FK (subcontract retention/advance) added in **I1**; `applied_to_ipc` FK added in **E2**.

**Engine** (pure functions): `engine_core/construction/escalation.py`
(`compute_escalation_factor` = Σ wᵢ·(currᵢ/baseᵢ − 1); `compute_escalation_amount`) and
`retention.py` (`retention_for_bill` with cumulative cap; `advance_recovery_for_bill` floored to
outstanding; `retention_balance`).

**APIs:** `construction/retention-ledger/fetch-retention`; `construction/advances/*` (fetch / create /
update / delete — outstanding-only edits); `construction/escalation/fetch-escalations` +
`compute-escalation` (computes & persists, audited as `GENERATE`). All writes audited;
`@require_hrm_permission('construction-billing', …)`.

---

## E2 — Interim Payment Certificate (client billing / AR)

**Feature slug:** `construction-billing` · **Base path:** `/api/project-management/construction/ipc/...`

| Model (`models/construction_billing.py`, migrations `0045`/`0046`) | Purpose |
|---|---|
| `InterimPaymentCertificate` | Client bill: gross / escalation / retention / advance recovery / **tax** / vat / `net_certified_amount`; status `draft → submitted → certified → invoiced → received` (`rejected`). Holds the posted `journal_entry`, the linked `client_receipt` FK (`receipt_management.Receipt`) + its `receipt_ref`. |
| `BillingMeasurement` | Links the `WorkMeasurement`s billed on the IPC (`ra_bill` FK added in I2). |
| `Contract.cost_center` (`0046`) | Cost/profit center the IPC GL legs post against (required at certify). |

**Engine** `engine_core/construction/ipc.py`: `compute_ipc` →
`net = gross + escalation − retention − advance_recovery + vat − tax`.

**Posting** `IPCPostingService.post_ipc_journal` (via `PostingEngine`, accounts from
`ConstructionAccountingConfig`, lines cost-center tagged):

```
Dr  Accounts Receivable          net_certified_amount
Dr  Retention Receivable         retention_amount
Dr  Advance Received (liability)  advance_recovery_amount
Dr  AIT / TDS Receivable          tax_amount        (client-withheld tax at source)
    Cr  Contract Revenue          gross + escalation
    Cr  VAT payable               vat_amount
```

The client pays AR net of the tax it withholds; that withholding is a claimable asset, so it is
debited to `ait_receivable_account`. The entry self-balances for **any** tax:
`(net + retention + advance + tax) = (gross + escalation + vat)`.

**Lifecycle:** `create-ipc` selects verified `WorkMeasurement`s → computes gross + retention
(capped) + advance recovery (floored to outstanding) + escalation/vat/tax → IPC draft + billing links.
`submit-ipc` → signatory (content type `InterimPaymentCertificate`). Final approval →
`IPCUtils.post_ipc_approval`: posts the GL entry, marks measurements `billed`, writes the
`RetentionLedger`, and recovers the mobilization advance. **`post-receipt` now creates, approves
and posts a real `receipt_management.Receipt`** (Dr Bank / Cr AR, allocated to the IPC via
`ReceiptService`), links it on `InterimPaymentCertificate.client_receipt`, and flips the IPC to
`received`. It is idempotent — a second call is blocked once a receipt exists. Rejection →
`post_ipc_rejection`.

**`post-receipt` payload:** `bank_account` (required), `receipt_date` (required), optional
`amount` (default `net_certified_amount`), `receipt_method` (default `EFT`), `currency`, `fx_rate`,
`cost_center` (default contract cost center), `payer_subsidiary_entity`, `payer_name` (default
contract `client_name`), `narration`, `ar_account` (default `ConstructionAccountingConfig.ar_account`).

**Verification:** `tests/project_management/planning_and_forecasting/test_construction_ipc.py`
(7 tests green): `compute_ipc` math, balanced `Dr AR / Cr Revenue` posting with retention/advance
legs, **client-withheld tax → balanced `Dr AIT receivable` leg**, retention-ledger + advance-recovery
side effects, idempotent re-certification, **real-Receipt creation + posting (`Dr Bank / Cr AR`,
allocated to the IPC)**, and double-receipt guard.

---

## F1 — WIP relief document (Dr COGS / Cr WIP)

**Feature slug:** `wip` · **Base path:** `/api/project-management/wip/...`

Capitalized WIP (from project-tagged material issues, B1) must eventually become cost of sales.
F1 makes that an **explicit, approvable** cost transfer. F2's POC run reuses the **same** relief
path — there is no parallel posting route.

| Model (`models/wip.py`, migration `0048`) | Purpose |
|---|---|
| `WIPReliefDocument` | Header: `project`, optional `contract`, `trigger` (manual/milestone/completion/poc), `relief_date`, `total_amount_base`, status `draft → submitted → approved → reversed` (`rejected`), `journal_entry`, `source_*` (set when a POC run drives it). |
| `WIPReliefLine` | One relief amount against a `(project, cost_center, item_category)` WIP-balance dimension. |

**Subledger** `WIPPostingService.relieve(doc, journal_entry)` / `reverse_relief(doc)`: writes one
`RELIEVE` `WIPEntry` per line and bumps `WIPBalance.relieved_base` under `select_for_update`,
**guarding each line against the balance's outstanding WIP** (cannot relieve more than capitalized −
already-relieved). The service never posts GL itself.

**Posting** `WIPReliefPostingService` (via `PostingEngine`, GENERAL `revenue_recognition_journal`,
accounts category-first then config fallback, cost-center tagged):

```
Dr  COGS / contract cost    (ItemCategory.cogs_account  → else config.cogs_account)
    Cr  WIP control         (ItemCategory.wip_account    → else config.wip_control_account)
```

Reversal posts the **mirror** entry (`Dr WIP / Cr COGS`) — these entries stay `SUBMITTED` by house
convention, so reversal is an explicit mirror rather than `PostingEngine.reverse_entry` (which
requires `POSTED`); the reversal carries a distinct `external_id` (`REV-<id>`).

**Lifecycle:** `create-relief` → draft (+ lines, total). `submit-relief` → signatory (content type
`WIPReliefDocument`). Final approval → `WIPReliefUtils.post_relief_approval`: posts the GL entry,
relieves the subledger, links the entry, status `approved`. `reverse-relief` posts the mirror entry,
restores balances, flips entries `REVERSED`. Rejection → `post_relief_rejection`.

**Verification:** `tests/project_management/planning_and_forecasting/test_wip_relief.py` (3 tests
green): balanced `Dr COGS / Cr WIP` posting + balance drop + `RELIEVED` entry; over-relief guard
(cannot exceed outstanding); reversal restores the balance and posts the mirror entry.

---

## F2 — POC revenue recognition + automated WIP relief (P&L linkage)

**Feature slug:** `construction-billing` · **Base path:** `/api/project-management/construction/revenue-recognition/...`

Construction revenue is recognised **over time** (IFRS 15), not only when billed. Billing (the IPC,
E2) already credits Revenue for what was billed; the POC run posts the *reconciling adjustment* so
revenue-in-GL trends to the recognised-to-date figure, parking the difference as a contract asset /
liability. This is the **P&L ↔ balance-sheet linkage** that makes the WIP report (G2) reconcile.

| Model (`models/construction_billing.py`, migration `0049`) | Purpose |
|---|---|
| `RevenueRecognitionRun` | Per-contract POC run as of a date: `method` (cost_to_cost/measured/manual), `percent_complete`, snapshots (contract value, estimated cost, cost incurred), recognised revenue/cost to date, period delta, billed-to-date, `unbilled_amount` / `deferred_amount`, status `draft → posted → reversed`, `journal_entry`, `wip_relief` FK. |

**Engine** `engine_core/construction/poc.py` `compute_poc`: % = **cost-to-cost** (cost incurred ÷
estimated cost) by default, or a measured-%/manual override; clamped to 0–100 % (the "incorrect
figures" pitfall). Returns recognised revenue/cost to date, the period deltas, and the signed
per-account deltas (`d_unbilled` / `d_deferred` / `revenue_adjustment`) that self-balance.

**Inputs resolved by `RevenueRecognitionUtils`:** cost incurred = Σ `WIPBalance.capitalized_base` for
the project; billed-to-date = Σ certified IPC revenue (gross + escalation); estimated cost =
payload override, else latest `RollingForecast.eac_base` for the project budget. Prior cumulative
position comes from the last **posted** run, so each run posts only the *change*.

**Posting on `post-run`** (two legs, both via `PostingEngine`, GENERAL `revenue_recognition_journal`):

```
1. WIP relief for the period cost (F1 path — reuses WIPReliefDocument, trigger='poc'):
   Dr  COGS            period_cost          Cr  WIP control      period_cost
2. Revenue reconciliation (signed deltas → one balanced entry):
   recognised > billed (underbilled):   Dr  Unbilled Receivable   Cr  Revenue
   billed > recognised (overbilled):    Dr  Revenue               Cr  Deferred Revenue
```

The period cost is relieved across the project's outstanding `WIPBalance` rows (FIFO, capped to
outstanding) — keeping **WIP relief the single cost truth**; no parallel cost posting. `post-run`
re-computes on fresh data before posting. `reverse-run` posts the mirror revenue entry and reverses
the linked WIP relief (restoring `WIPBalance`).

**Lifecycle:** `preview` (compute, no persist) → `create-run` (draft snapshot) → `post-run` (GL +
auto WIP relief) → `reverse-run`. All writes audited; history + model-history endpoints.

**Verification:** `tests/project_management/planning_and_forecasting/test_revenue_recognition.py`
(3 tests green): underbilled run posts `Dr Unbilled / Cr Revenue` + relieves WIP `Dr COGS / Cr WIP`
(balance drops); overbilled run posts `Dr Revenue / Cr Deferred Revenue`; reversal undoes both the
revenue entry and the WIP relief (balance restored).

---

## H1 — Variation Orders

**Feature slug:** `construction-vo` · **Base path:** `/api/project-management/construction/variation-orders/...`

Variations *extend* (do not duplicate) the Phase 1 `ScopeChangeRequest` with BOQ/contract-value
impact. On approval the signatory hook atomically revises the contract value and applies the BOQ
changes — so a VO that raised a BOQ quantity also lifts the D1 over-measurement cap, and the revised
contract value flows straight into the WIP report (G2).

| Model (`models/construction_contract.py`, migration `0051`) | Purpose |
|---|---|
| `VariationOrder` | `contract`, `project`, optional `scope_change_request` link, `vo_no`, `vo_type` (addition/omission/rate_change/extra_item), `contract_value_impact` (signed), `time_impact_days`, status `draft → submitted → under_review → approved → rejected → implemented → cancelled`, `revised_contract_value`. |
| `VariationOrderLine` | BOQ-level change: `action` (add/omit/rate_change/new_item), `boq_line` FK (null for new_item), `new_item_payload` JSON, `quantity`, `rate`, `amount`, `applied`. |

**Lifecycle:** `create-vo` (+ lines) → `submit-vo` → signatory (content type `VariationOrder`). Final
approval → `VariationOrderUtils.post_vo_approval`: `contract.contract_value += contract_value_impact`
(guarded non-negative), each line applied to the BOQ —

```
rate_change : boq.rate = line.rate                       → estimated_cost = qty × rate
add         : boq.quantity += line.quantity              → estimated_cost recomputed
omit        : boq.quantity  = max(qty − line.quantity, 0)→ estimated_cost recomputed
new_item    : create BOQHeaderLineItem from new_item_payload (needs boq_header + unit)
```

— lines flipped `applied`, status `implemented`, `revised_contract_value` recorded. Rejection →
`post_vo_rejection`. Line CRUD (`add-line` / `delete-line`) is allowed only while draft/rejected. A
Phase 3 budget revision off the revised BOQ/value is a follow-up (run `rolling-forecast/recompute`).

**Verification:** `tests/project_management/planning_and_forecasting/test_variation_order.py` (4 tests
green): approval revises contract value; omission reduces it; over-omission blocked (negative guard);
`rate_change` line updates the BOQ rate + estimated cost and marks the line applied.

---

## I1 — Subcontract commitment spine

**Feature slug:** `construction-contract` · **Base paths:** `/api/project-management/construction/subcontract-packages/...`, `.../work-orders/...`, `.../material-to-subcontractor/...`

The commitment side of mixed self/subcontract execution. A package/work order is its **own
commitment** — it does **not** reuse the PO/GRN goods pipeline (the hybrid AP rule); the RA bill
(I2) posts the net payable into the existing AP layer.

| Model (`models/construction_subcontract.py`, migration `0052`) | Purpose |
|---|---|
| `SubcontractPackage` | Scope package let to a `supplier_management.Supplier` (or self-executed): value, retention/advance terms, `is_back_to_back`, status `draft → awarded → active → completed → closed`. |
| `SubcontractBOQLine` | Subcontractor rate vs client BOQ rate (margin). |
| `WorkOrder` | Instruction to a subcontractor *or* an own `Team`: scope, schedule_task, value, status `draft → issued → in_progress → completed → closed`. |
| `MaterialIssueToSubcontractor` | Our material issued to a SC (recoverable value charged back on the RA bill — §2A.4). |
| `WorkMeasurement.work_order` (FK added) | Ties a measurement to the WO it is executed against. |

**Lifecycle:** package `create-package` (+ BOQ lines) → `award-package` (records committed cost,
status awarded). Work order `create-work-order` → `issue-work-order`. Material-to-SC `create-record`.
All writes audited; `construction-contract` slug.

**Committed-cost pitfall (G2):** the WIP report's `committed_costs` now adds awarded/active
`SubcontractPackage.package_value` and issued standalone `WorkOrder.value` to the open-PO commitments.

**Verification:** `tests/project_management/planning_and_forecasting/test_subcontract.py` (3 tests
green): award records the commitment; award guards (subcontractor + positive value required); work
order issue transition.

---

## I2 — Subcontractor RA bills (hybrid AP adapter)

**Feature slug:** `construction-billing` · **Base path:** `/api/project-management/construction/ra-bills/...`

The **payable** side of construction delivery. The RA bill is a first-class Phase-11 document that
owns construction logic (measurement, retention, advance recovery, escalation, material recovery,
cumulative billing) and posts the net payable into the **existing AP layer** — it does **not** reuse
the PO/GRN goods pipeline (the hybrid rule). `Payment` settles it.

| Model (`models/construction_billing.py`, migrations `0053`/`0054`) | Purpose |
|---|---|
| `SubcontractorRABill` | `package`/`work_order`/`subcontractor`, `ra_no`, gross/escalation/material_recovery/retention/advance_recovery/ait/vat → `net_payable_amount`, status `draft → submitted → certified → posted_to_ap → paid` (`rejected`), `ap_payable_ref`, `payment` FK, `journal_entry`. |
| `BillingMeasurement.ra_bill` (FK) | A measurement may appear on one client IPC **and** one subcontractor RA (back-to-back), never twice on the same side. |
| `RetentionLedger.package` / `AdvancePayment.package` (FKs added, `0054`) | Subcontract-side retention/advance. |

**Engine** `engine_core/construction/ra_bill.py` `compute_ra_bill` →
`net = gross + escalation − material_recovery − retention − advance_recovery − ait + vat`.

**Posting** `RABillPostingService.post_ra_journal` (via `PostingEngine`, PURCHASE `ra_bill_journal`,
accounts from `ConstructionAccountingConfig`, cost-center tagged — resolved from the package's
project contract):

```
Dr  WIP / Subcontract cost   gross + escalation
Dr  VAT (input)              vat
    Cr  Accounts Payable      net_payable
    Cr  Retention Payable     retention
    Cr  Advance Recovery      advance_recovery
    Cr  Material recovery      material_recovery
    Cr  AIT / WHT payable      ait
```

Self-balancing for any split: `(gross + escalation + vat) = (net + retention + advance + material + ait)`.

**Lifecycle:** `create-ra-bill` (computes retention from `package.retention_pct`, advance recovery
floored to the package advance balance) → `submit-ra-bill` → signatory (content type
`SubcontractorRABill`). Final certification → `RABillUtils.post_ra_approval`: posts the AP GL, writes
the `RetentionLedger` (package side), recovers the `AdvancePayment`, applies the material recovery
across our `MaterialIssueToSubcontractor` records (FIFO), logs a `ProcurementTransactionLog`
(`SUBCONTRACT_RA_POSTED`, goods FKs null), status `posted_to_ap`. `pay-ra-bill` creates, approves and
posts a real `accounting.payment_management.Payment` (VENDOR, allocated to the RA bill) and flips to
`paid`. Recognised cost is the GL WIP debit (picked up by planning `sync_actuals` — single cost truth);
**no PO/GRN/VendorBill goods records are created.**

**Verification:** `tests/project_management/planning_and_forecasting/test_ra_bill.py` (3 tests green):
`compute_ra_bill` math; certification posts a balanced `Dr WIP 100,000 / Cr AP 73,000` (+ retention
5k / advance 10k / material 10k / AIT 2k) entry, writes the retention ledger, recovers the advance,
and applies the material recovery; idempotent re-certification.

---

## J1 + J2 — Site execution

**Feature slug:** `construction-site` · **Base paths:** `/api/project-management/construction/material-reconciliation/...`, `.../equipment-logs/...`, `.../daily-progress-reports/...`, `.../productivity-norms/...`

Operational site records (no GL) that feed cost, schedule and the AI feature store.

| Model (`models/construction_site_exec.py`, migration `0055`) | Purpose |
|---|---|
| `MaterialReconciliation` | BOQ-theoretical vs issued vs consumed vs measured; **wastage** computed (consumed − baseline, %; value = wastage × rate). |
| `EquipmentLog` | Daily plant & machinery: working/idle/breakdown hours (`utilisation_pct` property), fuel, hire cost. |
| `DailyProgressReport` + `DPRLine` | Site diary: weather + lost-hours, summary/issues, lines (labour/equipment/work_done/material); unique `(project, report_date, location_ref)`; status `draft → submitted → approved`. |
| `ProductivityNorm` | Expected crew output/day, compared against measured `WorkMeasurement`/`DPRLine` actuals. |

**Integrations:** on `submit`, a DPR with `weather_lost_hours > 0` raises a Phase 4
`DelayEvent(delay_type='weather')` against the project's schedule (best-effort — a safe no-op when no
schedule exists; the reference is stored on `delay_event_ref`). Reconciliation wastage feeds Phase 3
cost / Phase 10 wastage predictors; productivity variance feeds Phase 2 / Phase 10.

**Lifecycle:** reconciliation/equipment/norm are CRUD (reconciliation computes wastage on create). DPR
`create` (+ lines) → `add-line` → `submit` (weather→DelayEvent) → `approve`. All writes audited.

**Verification:** `tests/project_management/planning_and_forecasting/test_site_execution.py` (3 tests
green): reconciliation wastage compute, equipment utilisation %, DPR create→submit→approve with the
weather branch (safe no-op without a schedule).
