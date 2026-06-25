# Construction Contract, Site Execution & WIP (Phase 11)

**Last reviewed:** 2026-06-25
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
| D | D1 | `WorkMeasurement` + `BillingMeasurement` + physical EVM | 📋 Planned |
| E | E1/E2 | Contract finance + IPC billing/AR | 📋 Planned |
| F | F1/F2 | WIP relief + POC revenue recognition (P&L linkage) | 📋 Planned |
| G | G1/G2 | WIP calc methods + WIP report (over/under-billing) | 📋 Planned |
| H | H1 | Variation orders | 📋 Planned |
| I | I1/I2 | Subcontract commitment + RA bills + hybrid AP adapter | 📋 Planned |
| J | J1/J2 | Site execution (reconciliation, equipment, DPR, productivity) | 📋 Planned |
| K | K1 | Documentation & tracker reconciliation | 🚧 In progress |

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
| `unbilled_receivable_account` | POC recognition | recognised > billed → contract asset (ASSET) — underbilled |
| `deferred_revenue_account` | POC recognition | billed > recognised → contract liability (LIABILITY) — overbilled |
| `wip_control_account` | WIP capitalize/relief | WIP control (ASSET); fallback + subcontract WIP debit |
| `cogs_account` | WIP relief | Dr contract cost / COGS (EXPENSE); fallback to category cogs |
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
