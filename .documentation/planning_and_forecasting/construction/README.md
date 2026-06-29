# Construction Contract, Site Execution & WIP (Phase 11)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-29
**Module path:** `project_management/planning_and_forecasting/` (construction sub-features + the relocated WIP subledger)
**Base paths:** `/api/project-management/construction/...` and `/api/project-management/wip/...`
**Companion doc:** [WIP subledger, relief, POC & report](../wip/README.md)

> _As a construction/EPC delivery business I want contract administration, BOQ-quantity progress,
> client billing (IPC), subcontractor billing (RA bills on the existing AP rails), variation orders,
> site execution (DPR, equipment, reconciliation, productivity), a WIP cost ledger and a WIP report
> (revised estimate, % complete, over/under-billing) — so the planning module is purpose-built for
> construction and my WIP reconciles to the P&L._

Phase 11 makes Planning & Forecasting **construction-aware**. It builds **on top of** the generic
Phase 1–10 engines and **integrates with** (never forks) the existing BOQ, requisition, procurement
(AP), accounting (GL / payment / receipt) and inventory modules. The standalone WIP subledger that
used to live in `inventory_management/work_in_progress/` was **relocated here** and completed with
WIP relief, percentage-of-completion (POC) revenue recognition, and the WIP report.

SDD: [`.claude/planning_and_forecasting/PHASE_11_construction_contract_and_site_execution.md`](../../../.claude/planning_and_forecasting/PHASE_11_construction_contract_and_site_execution.md).

---

## 1. The two money flows (read this first)

Construction has **two opposite billing directions** that both draw on the *same* measured BOQ
quantities (back-to-back), plus a **cost ledger (WIP)** in the middle and **revenue recognised over
time** on top:

```mermaid
flowchart LR
    subgraph Field["Site / field"]
        WM["WorkMeasurement<br/>(BOQ qty done)"]
    end
    subgraph Cost["Cost ledger"]
        MI["Material Issue<br/>(project-tagged)"] -->|Dr WIP / Cr Inventory| WIP[("WIPBalance<br/>capitalized − relieved")]
        RA["Subcontractor RA bill"] -->|Dr WIP / Cr AP| WIP
        WIP -->|"Dr COGS / Cr WIP<br/>(relief / POC)"| COGS["COGS / P&L"]
    end
    subgraph ClientSide["Client (receivable)"]
        WM --> IPC["InterimPaymentCertificate"]
        IPC -->|Dr AR / Cr Revenue| AR["Accounts Receivable"]
        AR -->|Dr Bank / Cr AR| RCPT["receipt_management.Receipt"]
    end
    subgraph SubSide["Subcontractor (payable)"]
        WM --> RA
        RA -->|Cr AP| AP["Accounts Payable"]
        AP -->|Dr AP / Cr Bank| PAY["payment_management.Payment"]
    end
    subgraph Recognition["Revenue recognition (IFRS 15)"]
        POC["RevenueRecognitionRun (POC %)"] -->|"earned − billed"| UNBILLED["Unbilled receivable /<br/>Deferred revenue"]
        WIP -.->|cost incurred| POC
        IPC -.->|billed| POC
    end
    WIP --> REPORT["WIP report<br/>(% complete, over/under-billing)"]
    POC -.->|reconciles| REPORT
```

**Mental model:**
- **Cost** enters WIP (an asset) from material issues and subcontractor RA bills, and leaves WIP to
  COGS (the P&L) either by an explicit **WIP relief** or automatically by **POC recognition**.
- **Revenue (billing-first)** is booked when a client **IPC** is certified (`Dr AR / Cr Revenue`).
- **Revenue (over-time)** is then trued-up by **POC**: it posts only the *difference* between
  earned (`% × contract value`) and billed, as an **unbilled receivable** or **deferred revenue**.
- The **WIP report** sits on top and reconciles all of it.

**One hard rule:** every GL posting goes through `accounting.journal.posting_engine.PostingEngine`
only — no model writes its own ledger rows. Each posting service builds a balanced `JournalEntry` +
`JournalLine`s (cost-center tagged) and calls `PostingEngine().post_entry(entry, create=True)`.

> **House convention — SUBMITTED vs POSTED.** `post_entry(create=True)` validates (period OPEN,
> balanced, COA context, subledger) and assigns a `doc_no`, but leaves the entry `status='SUBMITTED'`
> (final `POSTED` is a separate finalization step). All Phase 11 GL tests therefore assert
> `entry.doc_no` is truthy, *not* `status == 'POSTED'`. Reversals are posted as explicit **mirror
> entries** (swap Dr/Cr) rather than `PostingEngine.reverse_entry` (which requires `POSTED`).

---

## 2. Architecture & build status

```mermaid
flowchart TD
    subgraph models["models/ (sub-modules)"]
        m1[construction_config.py]
        m2[construction_contract.py<br/>Contract · VariationOrder]
        m3[construction_site.py<br/>WorkMeasurement]
        m4[construction_subcontract.py<br/>Package · WorkOrder]
        m5[construction_finance.py<br/>Retention · Advance · Escalation]
        m6[construction_billing.py<br/>IPC · RA bill · RevRec]
        m7[construction_site_exec.py<br/>Reconciliation · DPR · Equipment]
        m8[wip.py<br/>WIPEntry · WIPBalance · Relief]
    end
    subgraph engines["engine_core/ (pure, no I/O)"]
        e1[construction/ ipc · ra_bill · retention<br/>escalation · physical_evm · poc]
        e2[wip/ methods · report]
    end
    subgraph features["features (thin ViewSet + Utils)"]
        f1[construction_contract/]
        f2[construction_site/]
        f3[construction_billing/]
        f4[wip_feature/]
    end
    subgraph rails["Reused platform rails"]
        r1[PostingEngine GL]
        r2[Signatory engine]
        r3[receipt_management]
        r4[payment_management]
        r5[AuditLogMixin]
    end
    models --> features
    engines --> features
    features --> rails
```

| Group | Chunk | Scope | Status |
|---|---|---|---|
| A | A1 | Scaffold + additive enums + GL config (`ConstructionAccountingConfig`) | ✅ Done |
| B | B1/B2 | Relocate WIP subledger from inventory; rewire material-issue | ✅ Done |
| C | C1 | `Contract` + `ContractMilestone` + signatory | ✅ Done |
| D | D1 | `WorkMeasurement` + physical EVM | ✅ Done |
| E | E1 | Contract finance models (retention/advance/escalation) | ✅ Done |
| E | E2 | `InterimPaymentCertificate` + IPC posting (incl. client-withheld tax) + real `Receipt` | ✅ Done |
| F | F1 | `WIPReliefDocument` + relief posting (Dr COGS / Cr WIP) + signatory | ✅ Done |
| F | F2 | POC revenue recognition + automated WIP relief (unbilled/deferred) | ✅ Done |
| G | G1/G2 | WIP revised-estimate methods + WIP report — see [wip/README.md](../wip/README.md) | ✅ Done |
| H | H1 | `VariationOrder` + lines — revises contract value + BOQ via signatory | ✅ Done |
| I | I1 | Subcontract packages, BOQ lines, work orders, material-to-SC | ✅ Done |
| I | I2 | `SubcontractorRABill` + hybrid AP adapter (Dr WIP / Cr AP) + payment | ✅ Done |
| J | J1/J2 | Site execution: reconciliation, equipment, DPR + lines, productivity norms | ✅ Done |
| K | K1 | Documentation & tracker reconciliation | ✅ Done |

Every transactional API is **audited** (`AuditLogMixin.log_action`) and exposes `get-*-history` +
`get-*-model-history` endpoints. Approvable documents go through the **generic signatory engine**.
All money decimals are `(20,3)` for totals, `(18,3)` for quantities/line amounts, `(6–9,3)` for
percentages. Migrations **0040–0056**.

---

## 3. GL configuration — `ConstructionAccountingConfig`

`models/construction_config.py` · migration `0040` (+ `0053` AP/material). One row **per company**;
it holds **no balances** — only FKs to the `accounting.Account` / `accounting.Journal` masters
`PostingEngine` posts through. Mirrors `procurement.ProcurementAccountingConfig`. Per-`ItemCategory`
`wip_account`/`cogs_account` still win for material-issue capitalization; these company-level
accounts are the controls/fallbacks and the home for the billing-specific accounts.

| Field | Type | Used by | GL role |
|---|---|---|---|
| `company` | OneToOne → CompanyModelSnapShot (PK) | all | scoping |
| `ar_account` | FK Account | IPC certify | Dr Accounts Receivable (ASSET) |
| `revenue_account` | FK Account | IPC / POC | Cr Contract Revenue (INCOME) |
| `retention_receivable_account` | FK Account | IPC | client-withheld retention (ASSET) |
| `advance_received_account` | FK Account | IPC | client mobilization advance (LIABILITY) |
| `ait_receivable_account` | FK Account | IPC certify | client-withheld tax / AIT receivable (ASSET) |
| `unbilled_receivable_account` | FK Account | POC | recognised > billed → contract asset (ASSET) |
| `deferred_revenue_account` | FK Account | POC | billed > recognised → contract liability (LIABILITY) |
| `wip_control_account` | FK Account | WIP capitalize/relief | WIP control (ASSET); subcontract WIP debit |
| `cogs_account` | FK Account | WIP relief | Dr contract cost / COGS (EXPENSE) |
| `ap_control_account` | FK Account | RA bill certify | Accounts Payable control (LIABILITY) |
| `material_recovery_account` | FK Account | RA bill certify | our material recovered from SC (clearing; falls back to WIP) |
| `retention_payable_account` | FK Account | RA bill certify | retention withheld from SC (LIABILITY) |
| `advance_recovery_account` | FK Account | RA bill certify | SC advance / recovery clearing (ASSET) |
| `ait_payable_account` | FK Account | RA bill certify | withholding tax payable (LIABILITY) |
| `vat_account` | FK Account | IPC / RA bill | VAT leg |
| `ipc_journal` / `ra_bill_journal` / `revenue_recognition_journal` | FK Journal | posting | SALES / PURCHASE / GENERAL journals for auto-entries |

Each posting service raises an actionable `ValidationError` naming the exact missing config field, so
go-live config gaps fail loudly rather than posting a wrong entry.

### Additive enum changes (no schema break)
- `BudgetActualLink.ACTUAL_SOURCE_CHOICES` += `subcontract_ra`, `wip_relief` — so subcontract &
  recognised cost roll into Phase 3 budget variance via `sync_actuals`.
- `procurement.ProcurementTransactionLog.TransactionType` += `SUBCONTRACT_RA_POSTED` / `_PAID` /
  `_REVERSED` — so subcontract payables appear in the procurement/AP transaction ledger.

---

## 4. Contract administration (C1)

`models/construction_contract.py` · `construction_contract/{views,utils}.py` · slug
`construction-contract` · base `/construction/contracts/...`, `/construction/contract-milestones/...`.

The client-facing main contract carries the commercial terms that drive billing and finance.

### Models & key fields

**`Contract`**

| Field | Meaning |
|---|---|
| `project` / `company` | owning project + company (scoping) |
| `contract_no`, `title`, `client_name`, `client_ref` | identity |
| `contract_type` | `lump_sum` / `item_rate` / `cost_plus` / `epc` / `percentage_rate` |
| `contract_value` | **current** contract value — VOs (H1) mutate this; the WIP report reads it |
| `original_value` | snapshot of the value at first approval (set in `post_contract_approval`) |
| `currency` | `accounting.Currency` |
| `cost_center` | **the GL analysis dimension** for every IPC/relief/POC/RA line on this contract (required before certifying an IPC) |
| `retention_pct`, `retention_cap_pct` | retention withheld per bill + cumulative cap |
| `mobilization_advance_pct`, `advance_recovery_pct` | client advance + recovery rate |
| `has_escalation`, `escalation_formula` (JSON) | price-escalation clause weights |
| `defect_liability_days` | DLP for retention release |
| `status` | `draft → submitted → active → on_hold → completed → closed` (`rejected`) |
| `approved_at`, `approved_by` | from signatory |

**`ContractMilestone`** links a Phase 1 `Milestone`; carries `milestone_value`, `trigger`
(`manual` / `physical_pct` / …), `target_pct`, `target_date`, `status`.

### Lifecycle & critical functions (`ContractUtils`)

```mermaid
stateDiagram-v2
    [*] --> draft: create
    draft --> submitted: submit (signatory)
    rejected --> submitted: re-submit
    submitted --> active: post_contract_approval
    submitted --> rejected: post_contract_rejection
    active --> completed
    completed --> closed
```

- `create(payload)` — resolves the project + its company, auto-generates `contract_no`
  (`generate_unique_code`), validates percentages 0–100 and non-negative value (serializer).
- `submit(contract_id)` — guards `draft`/`rejected`, finds the company's `ERPSignatoryEngine` for the
  `Contract` content type, flips to `submitted`, and calls
  `ERPSignatoryApprovalUtils.create_approvals_for_task(...)`.
- `post_contract_approval(contract_id)` *(static signatory hook)* — `active`, stamps `approved_at`,
  and sets `original_value = contract_value` on first approval.
- `post_contract_rejection(contract_id)` — back to `rejected`.

**Integration:** `Contract.cost_center` is the cost/profit center (`cost_center.CostCenter`) that
tags every downstream GL line. The signatory dispatcher branch lives in
`system_manager/signatory_layer/erp_signatory_approval/utils.py` (`CONTRACT='contract'`).

---

## 5. Work measurement & physical EVM (D1)

`models/construction_site.py` · `construction_site/{views,utils}.py` · slug `construction-site` ·
base `/construction/measurements/...`. Engine: `engine_core/construction/physical_evm.py`.

BOQ-quantity progress is the authoritative source of *physical* % complete and earned value, and the
quantity both client IPCs and subcontractor RA bills bill against.

### Model — `WorkMeasurement`

| Field | Meaning |
|---|---|
| `project`, `company` | scoping |
| `boq_line` → `boq_management.BOQHeaderLineItem` | the measured item (carries `quantity`, `rate`, `unit`) |
| `schedule_task` → Phase 1 `ScheduleTask` | ties the measurement to the schedule for physical EVM |
| `work_order` → `WorkOrder` | the subcontract/own-crew WO this is executed against (I1) |
| `measurement_no` | sequential per project (`WM-0001`) |
| `previous_cum_qty`, `current_qty`, `cumulative_qty` | running-account quantities (`cumulative = previous + current`) |
| `rate_snapshot` | the BOQ rate captured at measurement time |
| `measured_value` | `current_qty × rate_snapshot` |
| `status` | `draft → submitted → verified → billed` |
| `measured_by`, `verified_by`, `verified_at` | joint-measurement attribution |

### Critical functions (`WorkMeasurementUtils`)

- `create(payload)` — computes `cumulative_qty` from the latest cumulative for the BOQ line + this
  period's `current_qty`, then enforces the **over-measurement guard**: `cumulative ≤ boq_line.quantity`
  unless an approved VO raised the BOQ quantity (raises `ValidationError` otherwise). Snapshots the
  rate and computes `measured_value`.
- `verify(measurement_id)` — joint measurement: flips to `verified`, then `_writeback_task_progress`
  upserts a Phase 1 `TaskProgressLog` with the task's **physical %** (`aggregate_physical_evm` over the
  latest cumulative per BOQ line on the task).
- `physical_progress(project_code)` — read surface: overall physical %, earned value, per-line.

**Engine** `physical_evm.py`: `physical_progress_pct = cumulative_qty ÷ boq_qty` (capped 100%),
`physical_earned_value = Σ(cumulative_qty × rate)`, `aggregate_physical_evm(lines)` rolls up a
weighted overall %.

```mermaid
flowchart LR
    M["measure (current_qty)"] --> G{"cumulative ≤ BOQ qty?"}
    G -- no --> X["blocked — raise a VO"]
    G -- yes --> V["verify"] --> TPL["TaskProgressLog (physical %)"]
    V --> BILL["available to IPC / RA (status=verified)"]
```

---

## 6. Contract finance — retention, advance, escalation (E1)

`models/construction_finance.py` · `construction_billing/{finance_views,finance_utils}.py` · slug
`construction-billing`. Engines: `retention.py`, `escalation.py`.

| Model | Purpose & key fields |
|---|---|
| `RetentionLedger` | retention held/released across bills. `contract`/`package` (one set per side), `bill_type` (`ipc`/`ra`), `bill_ref`, `held_amount`, `released_amount`, `balance`, `release_trigger` (`milestone`/`completion`/`dlp_expiry`/`manual`), `released_at`. |
| `AdvancePayment` | a mobilization/material/plant advance. `contract`/`package`, `advance_type`, `advance_amount`, `recovery_pct`, `balance` (outstanding), `status` (`outstanding`/`partially_recovered`/`recovered`). |
| `AdvanceRecoverySchedule` | per-bill recovery of an advance. `advance` (CASCADE), `bill_type`, `bill_ref`, `recovery_amount`, `recovered_at`. |
| `PriceEscalation` | formula escalation per period. `contract`, `period_*`, `base_indices`/`current_indices` (JSON), `escalation_factor`, `applicable_value`, `escalation_amount`, `applied_to_ipc`. |

**Engine logic**
- `retention_for_bill(gross, pct, *, prior_cumulative_retention, contract_value, retention_cap_pct)`
  — `gross × pct`, capped so cumulative retention never exceeds `retention_cap_pct × contract_value`
  (cap skipped when `retention_cap_pct` is `None`, e.g. subcontract RA bills).
- `advance_recovery_for_bill(gross, recovery_pct, *, outstanding_balance)` — `min(gross × pct,
  outstanding)`, floored at 0.
- `compute_escalation_factor(base, current, weights)` — `Σ wᵢ × (currentᵢ/baseᵢ − 1)`;
  `compute_escalation_amount(applicable_value, factor)`.

These are pure; the IPC/RA flows call them and persist the resulting ledgers on certification.

---

## 7. Client billing — Interim Payment Certificate (E2)

`models/construction_billing.py` · `construction_billing/{ipc_views,ipc_utils,ipc_posting_service}.py`
· slug `construction-billing` · base `/construction/ipc/...`. Engine:
`engine_core/construction/ipc.py`.

The **receivable** side. An IPC aggregates certified `WorkMeasurement` value for a period, applies
escalation/retention/advance-recovery/VAT/withholding tax, and on certification posts `Dr AR / Cr
Revenue` through `PostingEngine`.

### Model — `InterimPaymentCertificate` (key fields)

| Field | Meaning |
|---|---|
| `contract`, `company`, `ipc_no` | identity (sequential per contract) |
| `period_from/to` | billing period |
| `gross_work_value` | Σ measured value billed this certificate |
| `escalation_amount` | from `PriceEscalation` |
| `retention_amount` | `gross × retention_pct`, capped |
| `advance_recovery_amount` | recovered mobilization advance |
| `tax_amount` | **client-withheld tax at source (AIT/TDS)** — deducted from what the client pays |
| `vat_amount` | VAT added to what the client pays |
| `previous_cum_value` | cumulative certified value before this IPC |
| `net_certified_amount` | `gross + escalation − retention − advance_recovery + vat − tax` |
| `status` | `draft → submitted → certified → invoiced → received` (`rejected`) |
| `journal_entry` | the posted GL entry |
| `client_receipt` → `receipt_management.Receipt` + `receipt_ref` | the posted collection |
| `certified_by`, `certified_at` | from signatory |

`BillingMeasurement` links the `WorkMeasurement`s consumed by a bill — `ipc` **and/or** `ra_bill`
FK — so the same measured quantity is billed once on the client side and once on the SC side
(back-to-back), never twice on the same side.

### Engine + GL posting

`compute_ipc(gross, *, escalation, retention, advance_recovery, vat, tax)` returns the full
breakdown incl. `net_certified_amount` and `revenue_value = gross + escalation`.

`IPCPostingService.post_ipc_journal(ipc)` posts (cost-center = `contract.cost_center`):

```
Dr  Accounts Receivable          net_certified_amount
Dr  Retention Receivable         retention_amount
Dr  Advance Received (liability) advance_recovery_amount
Dr  AIT / TDS Receivable         tax_amount          ← client-withheld tax
    Cr  Contract Revenue         gross + escalation
    Cr  VAT payable              vat_amount
```

The client pays AR net of withholding; that withholding is a claimable asset, so it is debited. The
entry **self-balances for any tax**: `(net + retention + advance + tax) = (gross + escalation + vat)`.

### Lifecycle & critical functions (`IPCUtils`)

```mermaid
stateDiagram-v2
    [*] --> draft: create-ipc (from verified measurements)
    draft --> submitted: submit-ipc (signatory)
    submitted --> certified: post_ipc_approval (GL + ledgers)
    submitted --> rejected: post_ipc_rejection
    certified --> received: post-receipt (real Receipt)
    invoiced --> received: post-receipt
```

- `create(payload)` — selects **verified** measurements on the contract's project, sums `gross`,
  computes retention (capped), advance recovery (floored to the outstanding mobilization advance),
  and escalation/VAT/**tax** from the payload; persists the IPC + `BillingMeasurement` links.
- `submit(ipc_id)` — signatory (content type `InterimPaymentCertificate`).
- `post_ipc_approval(ipc_id)` *(static hook)* — posts the GL, marks the measurements `billed`, writes
  the `RetentionLedger`, and recovers the `AdvancePayment` (idempotent: no-op if already `certified`).
- `post_receipt(ipc_id, payload)` — **creates, approves and posts a real
  `receipt_management.Receipt`** (`Dr Bank / Cr AR`) via `ReceiptService`, allocated to the IPC; links
  it on `client_receipt` and flips the IPC to `received`. Blocks a second receipt.

**Integration:** receipt rides `accounting.receipt_management` (single source of the cash leg); the
AR credited by the receipt is the same control debited at certification.

---

## 8. Variation orders (H1)

`construction_contract/{vo_views,vo_utils}.py` · slug `construction-vo` · base
`/construction/variation-orders/...`.

Variations **extend** (don't duplicate) the Phase 1 `ScopeChangeRequest` with BOQ/contract-value
impact. On approval the signatory hook **atomically** revises the contract value and applies the BOQ
changes — so a VO that raised a BOQ quantity also lifts the D1 over-measurement cap, and the revised
value flows straight into the WIP report.

| Model | Key fields |
|---|---|
| `VariationOrder` | `contract`/`project`, `scope_change_request` (link), `vo_no`, `vo_type` (`addition`/`omission`/`rate_change`/`extra_item`), `contract_value_impact` (signed), `time_impact_days`, `status` (`draft → submitted → under_review → approved → rejected → implemented → cancelled`), `revised_contract_value`. |
| `VariationOrderLine` | `action` (`add`/`omit`/`rate_change`/`new_item`), `boq_line` (null for new_item), `new_item_payload` (JSON), `quantity`, `rate`, `amount`, `applied`. |

**`VariationOrderUtils.post_vo_approval`** (signatory hook) — guards non-negative result, sets
`contract.contract_value += contract_value_impact`, then applies each line to the BOQ:

```
rate_change : boq.rate = line.rate                        → estimated_cost = qty × rate
add         : boq.quantity += line.quantity               → estimated_cost recomputed
omit        : boq.quantity  = max(qty − line.quantity, 0) → estimated_cost recomputed
new_item    : create a BOQHeaderLineItem from new_item_payload (needs boq_header + unit)
```

…flips lines `applied`, status `implemented`, records `revised_contract_value`. A Phase 3 budget
revision off the revised BOQ/value is a follow-up (`rolling-forecast/recompute`).

---

## 9. Subcontract commitment (I1)

`models/construction_subcontract.py` · `construction_contract/{subcontract_views,subcontract_utils}.py`
· slug `construction-contract`.

The commitment side of mixed self/subcontract execution. A package/work order is its **own
commitment** — it does **not** reuse the PO/GRN goods pipeline.

| Model | Purpose & key fields |
|---|---|
| `SubcontractPackage` | scope let to a `supplier_management.Supplier` (or `execution_mode='self'`): `package_no`, `package_value`, `retention_pct`/`advance_pct`/`advance_recovery_pct`, `is_back_to_back`, `status` (`draft → awarded → active → completed → closed`). M2M `scope_tasks`/`scope_works`. |
| `SubcontractBOQLine` | subcontractor rate vs client BOQ rate (margin): `boq_line`, `quantity`, `sub_rate`, `client_rate`, `amount`, `unit`. |
| `WorkOrder` | instruction to a subcontractor **or** an own `Team`: `issued_to_type`, `subcontractor`/`team`, `wo_no`, `scope_description`, `schedule_task`, `value`, `status` (`draft → issued → in_progress → completed → closed`). |
| `MaterialIssueToSubcontractor` | our material issued to a SC (recovered on the RA bill): `issue_value`, `recovered_value`, `outstanding_recovery` property. |

`SubcontractPackageUtils.award` records the committed cost (status `awarded`), `WorkOrderUtils.issue`
issues a WO. **Committed-cost pitfall (WIP report):** awarded/active package value + issued standalone
work-order value are added to the WIP report's `committed_costs`.

---

## 10. Subcontractor RA bills — hybrid AP adapter (I2)

`construction_billing/{ra_bill_views,ra_bill_utils,ra_bill_posting_service}.py` · slug
`construction-billing` · base `/construction/ra-bills/...`. Engine:
`engine_core/construction/ra_bill.py`.

The **payable** side. The RA bill owns construction logic but posts the net payable into the
**existing AP layer** — it does **not** create `PurchaseOrder` / `GoodsReceiptNote` / `VendorBill` /
`PurchasePayableRecord` records (a `WorkOrder`/package is its own commitment, not a PO).

> **Why a custom AP posting and not `PurchasePayableRecord`?** That model hard-requires a GRN **and**
> a PO (goods pipeline). The hybrid rule forbids creating those for a subcontract, so the RA bill
> posts the AP GL directly via `PostingEngine` and is settled with a real `Payment`.

### Model — `SubcontractorRABill` (key fields)

`package`/`work_order`/`subcontractor`, `ra_no`, `previous_cum_value`, `gross_work_value`,
`material_recovery_amount`, `retention_amount`, `advance_recovery_amount`, `escalation_amount`,
`ait_amount`, `vat_amount`, `net_payable_amount`, `status` (`draft → submitted → certified →
posted_to_ap → paid` / `rejected`), `ap_payable_ref`, `payment` FK + `payment_ref`, `journal_entry`.

### Engine + GL posting

`compute_ra_bill(...)` → `net = gross + escalation − material_recovery − retention − advance_recovery
− ait + vat`.

`RABillPostingService.post_ra_journal(ra, cost_center)` (cost-center resolved from the package's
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

Self-balancing: `(gross + escalation + vat) = (net + retention + advance + material + ait)`.

### Lifecycle & critical functions (`RABillUtils`)

```mermaid
stateDiagram-v2
    [*] --> draft: create-ra-bill
    draft --> submitted: submit-ra-bill (signatory)
    submitted --> posted_to_ap: post_ra_approval (AP GL + ledgers + tx-log)
    submitted --> rejected: post_ra_rejection
    posted_to_ap --> paid: pay-ra-bill (real Payment)
```

- `create` — computes retention from `package.retention_pct`, advance recovery floored to the package
  advance balance; persists the RA bill.
- `post_ra_approval` *(static hook)* — posts the AP GL, writes the package-side `RetentionLedger`,
  recovers the `AdvancePayment`, applies the material recovery across `MaterialIssueToSubcontractor`
  records (FIFO), and logs a `ProcurementTransactionLog` (`SUBCONTRACT_RA_POSTED`, goods FKs null).
- `pay(ra_id, payload)` — creates, approves and posts a real `payment_management.Payment` (VENDOR,
  allocated to the RA bill), flips to `paid`, logs `SUBCONTRACT_RA_PAID`.

Recognised cost is the GL WIP debit — planning `sync_actuals` picks it up (single cost truth).

---

## 11. Site execution (J1 + J2)

`models/construction_site_exec.py` · `construction_site/{site_exec_views,site_exec_utils}.py` · slug
`construction-site`. Operational records (no GL).

| Model | Purpose & computed fields |
|---|---|
| `MaterialReconciliation` | BOQ-theoretical vs issued vs consumed vs measured; **wastage** = consumed − baseline, `wastage_pct`, `wastage_value = wastage × rate` (computed on create). |
| `EquipmentLog` | daily plant & machinery: working/idle/breakdown hours (`utilisation_pct` property), fuel, hire. |
| `DailyProgressReport` + `DPRLine` | site diary; `weather` + `weather_lost_hours`; lines (`labour`/`equipment`/`work_done`/`material`); unique `(project, report_date, location_ref)`; `draft → submitted → approved`. |
| `ProductivityNorm` | expected crew output/day, compared against measured `WorkMeasurement`/`DPRLine` actuals. |

**Integration:** on `submit`, a DPR with `weather_lost_hours > 0` raises a Phase 4
`DelayEvent(delay_type='weather')` against the project's schedule (best-effort — a safe no-op when no
schedule exists; reference stored on `delay_event_ref`).

---

## 12. Cross-module integration map

```mermaid
flowchart TD
    Phase11["Phase 11 construction"]
    Phase11 -->|"GL postings (only)"| PE["accounting PostingEngine"]
    Phase11 -->|"approvals"| SIG["system_manager signatory engine"]
    Phase11 -->|"client receipts"| RM["accounting.receipt_management"]
    Phase11 -->|"SC payments"| PM["accounting.payment_management"]
    Phase11 -->|"audit trail"| AUD["audit.AuditLogMixin + CRUDLog"]
    Phase11 -->|"BOQ qty/rate"| BOQ["project_management.boq_management"]
    Phase11 -->|"vendor master"| SUP["supplier_management.Supplier"]
    Phase11 -->|"material issued (project-tagged)"| INV["inventory_management material issue"]
    INV -->|"imports WIPPostingService"| Phase11
    Phase11 -->|"revised estimate (EAC)"| RF["Phase 3 RollingForecast"]
    Phase11 -->|"committed/actual cost"| BV["Phase 3 BudgetActualLink / sync_actuals"]
    Phase11 -->|"weather lost-hours"| DE["Phase 4 DelayEvent"]
    Phase11 -->|"physical %"| TPL["Phase 1 TaskProgressLog → Phase 4 EVM"]
    Phase11 -->|"VO ← link"| SCR["Phase 1 ScopeChangeRequest"]
```

| Boundary | Direction | Mechanism |
|---|---|---|
| GL | Phase 11 → accounting | every posting service builds a balanced entry → `PostingEngine.post_entry(create=True)` |
| Approvals | Phase 11 ↔ signatory | register content type, `submit` → `create_approvals_for_task`; dispatcher hooks `post_*_approval/rejection` |
| Client cash | Phase 11 → receipt_management | IPC `post-receipt` → `ReceiptService` (real `Receipt`) |
| SC cash | Phase 11 → payment_management | RA `pay-ra-bill` → `PaymentService` (real `Payment`, allocated to the RA) |
| Material capitalize | inventory → Phase 11 | material-issue imports the relocated `WIPPostingService` (sanctioned inward call) |
| Revised estimate | Phase 11 → Phase 3 | `RollingForecast` (WIP methods) feeds the WIP report's revised estimate |
| Cost roll-up | Phase 11 → Phase 3 | WIP/RA GL picked up by `sync_actuals`; enums `subcontract_ra`/`wip_relief` |
| Schedule | Phase 11 → Phase 1/4 | measurement → `TaskProgressLog`; DPR weather → `DelayEvent` |

See also: [accounting integration map §10](../../accounting/module_integration/accounting_integration_map.md)
and [procurement integration map (subcontractor RA)](../../procurement/module_integration/procurement_integration_map.md).

---

## 13. Permissions, signatory & testing

**Permission slugs:** `construction-contract`, `construction-vo`, `construction-billing`,
`construction-site`, `wip`. Every `@action` is `@require_hrm_permission(slug, action)` +
`permission_classes=[IsAuthenticated]`; company scope via
`UserAccessServiceUtils(request).get_user_company()` + `SystemManager._check_user_company_permission`.

**Signatory content types wired** (dispatcher in `erp_signatory_approval/utils.py`): `contract`,
`interimpaymentcertificate`, `wipreliefdocument`, `variationorder`, `subcontractorrabill` — each with
`post_*_approval` and `post_*_rejection` branches.

**Tests** (`tests/project_management/planning_and_forecasting/`): `test_construction_ipc` (7),
`test_wip_relief` (3), `test_revenue_recognition` (3), `test_wip_methods` (6), `test_wip_report` (3),
`test_variation_order` (4), `test_subcontract` (3), `test_ra_bill` (3), `test_site_execution` (3) =
**35 Phase 11 tests**; full planning suite **542 green**. GL tests assert balanced entries + the
`doc_no` convention. Run: `python manage.py test tests.project_management.planning_and_forecasting --keepdb`.

**Migrations:** `0040–0056` (generated; apply to dev only with confirmation).

---

## 14. Real-world worked example

> **Project:** *Riverside Bridge* — a BD 10,000,000 item-rate bridge contract for client *Acme
> Infra*. Earthworks (BD 2,000,000) is subcontracted to *BuildCo*; the rest is self-executed. 5%
> retention both ways; 10% mobilization advance; 60-day DLP. Numbers are illustrative base currency.

**① Set up.** Configure `ConstructionAccountingConfig` for the company (AR, revenue, WIP, COGS, AP,
retention/advance/AIT/VAT accounts + the three journals). Create the **Contract** (`contract_value`
10,000,000, `retention_pct` 5, `advance_recovery_pct` 10, `cost_center` = *Riverside* profit center)
→ `submit` → signatory → **active**; `original_value` is frozen at 10,000,000.

**② Mobilization advance.** Client pays a 1,000,000 mobilization advance → an `AdvancePayment`
(`advance_type='mobilization'`, `balance` 1,000,000). We pay *BuildCo* a 200,000 advance → an
`AdvancePayment` on the package.

**③ Award the subcontract.** Create a `SubcontractPackage` for *BuildCo* (earthworks, `package_value`
2,000,000, `retention_pct` 5, `advance_recovery_pct` 10) → `award`. The WIP report now shows
**committed cost 2,000,000**. A `WorkOrder` (`value` 2,000,000) is `issued`.

**④ Do the work, measure it.** Cement etc. is issued from stores against the project → material-issue
capitalizes **`Dr WIP / Cr Inventory` 500,000** (`WIPBalance.capitalized_base` = 500,000). Surveyors
record `WorkMeasurement`s; the over-measurement guard keeps cumulative ≤ BOQ qty. After joint
`verify`, each measurement writes physical % back to the schedule (`TaskProgressLog`).

**⑤ Subcontractor RA bill.** *BuildCo* claims 600,000 of earthworks. We raise a
`SubcontractorRABill`: gross 600,000, retention 30,000 (5%), advance recovery 60,000 (10%), material
recovery 20,000 (cement we issued them), AIT 12,000 → **net payable 478,000**. On `submit` →
signatory → `post_ra_approval` posts:

```
Dr  WIP/Subcontract  600,000
    Cr  AP             478,000
    Cr  Retention Pay   30,000
    Cr  Advance Rec     60,000
    Cr  Material Rec    20,000
    Cr  AIT Payable     12,000
```

`WIPBalance` is now 1,100,000; *BuildCo*'s advance drops to 140,000; a package `RetentionLedger` row
holds 30,000. `pay-ra-bill` later posts a real `Payment` (`Dr AP 478,000 / Cr Bank`).

**⑥ Client IPC.** We certify the same measured work to *Acme*: gross 1,000,000, escalation 0,
retention 50,000 (5%), advance recovery 100,000 (10%), VAT 0, withholding tax 30,000 → **net
certified 820,000**. `post_ipc_approval` posts:

```
Dr  AR                   820,000
Dr  Retention Receivable  50,000
Dr  Advance Received     100,000
Dr  AIT Receivable        30,000
    Cr  Contract Revenue 1,000,000
```

Measurements flip to `billed`; a contract `RetentionLedger` row holds 50,000; the client advance
drops to 900,000. **`billed-to-date` (revenue) = 1,000,000.** `post-receipt` later books a real
`Receipt` (`Dr Bank / Cr AR 820,000`).

**⑦ Variation order.** *Acme* adds extra piling worth 500,000 → a `VariationOrder` (`vo_type='addition'`,
`contract_value_impact` +500,000, a `rate_change`/`add` line). On approval: `contract_value` becomes
**10,500,000**, the BOQ quantities/rates update (lifting the measurement cap), status `implemented`.

**⑧ POC revenue recognition.** Month-end: cost incurred (WIP capitalized) = 1,100,000; the revised
estimated cost (`RollingForecast.eac_base`, via the cost-to-finish WIP method) = 9,000,000 →
**% complete = 12.2%**. Earned revenue = 12.2% × 10,500,000 = **1,281,000**. A
`RevenueRecognitionRun` (`post-run`):
- relieves the period cost to COGS via the F1 path: **`Dr COGS / Cr WIP`** (drops `WIPBalance`);
- since earned (1,281,000) > billed (1,000,000), books **`Dr Unbilled Receivable 281,000 / Cr
  Revenue 281,000`** — revenue-in-GL now equals the recognised figure, and the contract asset sits on
  the balance sheet (not as profit).

**⑨ WIP report.** `GET /wip/wip-report?contract=<id>` returns, all reconciled:

| Field | Value |
|---|---|
| Total contract value | 10,500,000 (incl. VO) |
| Original estimated cost | (baseline `bac_base`) |
| Revised estimated cost | 9,000,000 |
| % complete | 12.2% |
| Total costs to date | 1,100,000 |
| Committed costs | open POs + *BuildCo* package (net of billed) |
| Amount billed to date | 1,000,000 |
| Revenue received to date | Σ posted client receipts |
| Earned revenue | 1,281,000 |
| **Over/under-billed** | **+281,000 underbilled** → matches the POC run's unbilled-receivable GL balance |

The over/under-billing ties exactly to the F2 GL (`gl_reconciliation` block), so the WIP report
reconciles to the P&L and balance sheet — the financial capstone of the construction module.

```mermaid
sequenceDiagram
    participant C as Contract
    participant WM as WorkMeasurement
    participant WIP as WIPBalance
    participant RA as RA bill (BuildCo)
    participant IPC as IPC (Acme)
    participant POC as RevenueRecognitionRun
    participant R as WIP report
    C->>WM: measure verified BOQ qty
    WM->>RA: bill subcontractor (Dr WIP / Cr AP)
    WM->>IPC: bill client (Dr AR / Cr Revenue)
    RA->>WIP: + capitalized cost
    POC->>WIP: relieve to COGS (Dr COGS / Cr WIP)
    POC->>POC: earned − billed → unbilled/deferred
    WIP->>R: costs, % complete
    IPC->>R: billed
    POC->>R: over/under-billing (reconciles to GL)
```
