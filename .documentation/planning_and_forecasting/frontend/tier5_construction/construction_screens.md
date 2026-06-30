# Tier 5 — Construction Contract & Site Execution (Workspace ▸ Construction / Construction & WIP)

Backend: `../../construction/README.md`. Slugs `construction-contract`, `construction-vo`,
`construction-billing`, `construction-site`. Base path `/api/project-management/construction/...`.
**Signatory-gated** (Contract, IPC, VariationOrder, SubcontractorRABill). **Posts GL** via
PostingEngine; settles cash via receipt/payment modules.

This tier makes the module construction-aware: client contracts, BOQ-quantity work measurement &
physical EVM, client billing (IPC), subcontractor billing (RA bills), variation orders, subcontracts,
and site execution (DPR/equipment/reconciliation). **Money moves here** — every certify/post action
generates GL, so show a **`GLPreviewPanel`** before confirming. Lives under the global **Construction
& WIP** page (sub-tabbed) and the Workspace **Construction** tab (the project's contract).

---

## Screen A — Contracts & Milestones

**Purpose & impact.** The client-facing main contract — commercial terms (value, retention, advance,
escalation) that drive all billing. Signatory-approved; its `cost_center` tags every downstream GL
line. Without an active contract you can't bill.

**Where it lives.** Construction & WIP ▸ **Contracts** sub-tab; Workspace ▸ Construction.

**Data.** `/construction/contracts/` (+ `/contract-milestones/`): CRUD · `{id}/submit` (→ signatory).
Fields: `contract_no, title, client_name, contract_type (lump_sum/item_rate/cost_plus/epc/
percentage_rate), contract_value, original_value, currency, cost_center, retention_pct,
retention_cap_pct, mobilization_advance_pct, advance_recovery_pct, has_escalation, escalation_formula,
defect_liability_days, status (draft/submitted/active/on_hold/completed/closed/rejected), approved_*`.

**Layout.** Contract list → detail (`DetailsCard` of terms) + `SignatoryTimeline` + a milestones table
(linked Phase-1 milestone, milestone_value, trigger, target_pct/date, status).

**Buttons & actions.** Create · **Submit** (→signatory; `cost_center` required before IPC) · award/
issue handled via update.

**Workflow.** `draft → submitted → active → completed → closed`. On first approval `original_value` is
frozen (VOs later mutate `contract_value`).

**User walkthrough.** PM creates the Acme contract (value BD 10M, item_rate, 5% retention, 10%
advance, cost_center = Riverside profit center) → Submit → Director approves → Active.

**Insights & links.** Contract milestones → Schedule milestones (`EntityLink`); cost_center → GL.
Contract value feeds the WIP report.

---

## Screen B — Work Measurement (BOQ quantity + physical EVM)

**Purpose & impact.** Records BOQ-quantity progress in running accounts — the authoritative *physical*
% complete and the quantity both IPCs and RA bills bill against. Joint-measured & verified.

**Data.** `/construction/measurements/`: CRUD · `{id}/verify`. Fields: `boq_line, schedule_task,
work_order, measurement_no (WM-####), previous_cum_qty, current_qty, cumulative_qty, rate_snapshot,
measured_value, status (draft/submitted/verified/billed), measured_by, verified_by`. Read:
`physical_progress(project_code)`.

**Layout.** Measurements `SmartTableSection` (BOQ line, current/cumulative qty, value, status). A
physical-progress widget (overall % + per-line) and a chart. Create form captures `current_qty`
against a BOQ line; cumulative auto-computes.

**Rules.** **Over-measurement guard:** cumulative ≤ BOQ quantity unless an approved VO raised it —
surface the block ("Raise a VO to measure beyond BOQ quantity"). `verify` writes physical % back to
the schedule (`TaskProgressLog` → Forecast EVM).

**User walkthrough.** Surveyor records 600 m³ earthworks against BOQ line (cumulative 600 ≤ 5000 ok) →
joint **Verify** → the task's physical % updates on the Schedule/Forecast tabs; the measurement is now
billable.

**Insights & links.** Measurement → BOQ line + schedule_task (`EntityLink`); verified → available to
IPC/RA; physical % closes the loop to Forecast EVM.

---

## Screen C — Client Billing: Interim Payment Certificates (IPC)

**Purpose & impact.** The receivable side. Aggregates verified measurement value, applies escalation/
retention/advance-recovery/VAT/withholding tax, and on certification **posts `Dr AR / Cr Revenue`**,
then collects via a real Receipt. This is how the project gets paid.

**Data.** `/construction/ipc/`: CRUD · `{id}/submit` (→signatory) · `{id}/post-receipt`. Fields:
`ipc_no, period_from/to, gross_work_value, escalation_amount, retention_amount,
advance_recovery_amount, tax_amount (client-withheld), vat_amount, previous_cum_value,
net_certified_amount, status (draft/submitted/certified/invoiced/received/rejected), journal_entry,
client_receipt`.

**Layout.**
- IPC list → builder: select verified measurements for the period → computed breakdown card (gross,
  escalation, −retention, −advance recovery, +VAT, −tax, **net certified**). `SignatoryTimeline`.
- **`GLPreviewPanel`**: show the Dr/Cr lines (AR, retention rec, advance, AIT, revenue, VAT) **before**
  certifying.
- After certified: **Post Receipt** modal (bank, amount) → creates a real Receipt; status → received.

**Buttons & actions.**
| Action | Gate | Endpoint | Outcome |
|---|---|---|---|
| Create IPC | `create` | `create-ipc` | Draft from verified measurements |
| Submit | `certify` | `{id}/submit` | →signatory (certify) |
| (on approve) post GL | signatory hook | — | `Dr AR / Cr Revenue`; measurements→billed; retention/advance ledgers |
| Post Receipt | `post` | `{id}/post-receipt` | Real Receipt `Dr Bank / Cr AR`; status received |

**Workflow.** `draft → submitted → certified → invoiced → received` (`rejected`). Posting is idempotent.

**User walkthrough.** PM builds IPC-3 from the verified earthworks (gross BD 1M, −retention 50k,
−advance 100k, −AIT 30k → net 820k). Reviews the GL preview → Submit → certified → GL posts. Later
**Post Receipt** for 820k → received.

**Insights & links.** IPC → its measurements + journal entry + receipt (`EntityLink` to accounting/
receipt module); billed-to-date feeds the WIP report. Contractual milestones can trigger billing.

---

## Screen D — Subcontractor RA Bills

**Purpose & impact.** The payable side. Certifies subcontractor work, **posts `Dr WIP / Cr AP`** on the
existing AP rails (no PO/GRN/VendorBill), then pays via a real Payment. Recovers retention, advance and
our issued material.

**Data.** `/construction/ra-bills/`: CRUD · `{id}/submit` (→signatory) · `{id}/pay`. Fields:
`package/work_order/subcontractor, ra_no, gross_work_value, material_recovery_amount, retention_amount,
advance_recovery_amount, escalation_amount, ait_amount, vat_amount, net_payable_amount, status
(draft/submitted/certified/posted_to_ap/paid/rejected), ap_payable_ref, payment`.

**Layout.** Like IPC: builder from verified measurements (subcontractor side) → breakdown (gross,
−material recovery, −retention, −advance, −AIT, +VAT → **net payable**) → `GLPreviewPanel` (WIP, AP,
retention payable, advance, material recovery, AIT) → Submit → on approve GL posts → **Pay** (real
Payment).

**Buttons & actions.** Create · Submit (`certify`) · (on approve) post AP GL · **Pay** (`post` → real
Payment `Dr AP / Cr Bank`).

**Workflow.** `draft → submitted → posted_to_ap → paid`.

**User walkthrough.** BuildCo claims 600k earthworks → RA bill (−retention 30k, −advance 60k, −material
20k, −AIT 12k → net payable 478k). GL preview shows Dr WIP 600k. Submit → approve → posted_to_ap →
**Pay** 478k.

**Insights & links.** RA bill → package/work order + journal + payment (`EntityLink`); WIP debit feeds
budget `sync_actuals` and the WIP report. Material recovery links to MaterialIssueToSubcontractor.

---

## Screen E — Variation Orders

**Purpose & impact.** Construction variations that **revise the contract value and BOQ** on approval
(lifting the measurement cap). Extends the Phase-1 scope CR with commercial/BOQ impact.

**Data.** `/construction/variation-orders/` (+lines): CRUD · `{id}/submit` (→signatory). Fields:
`vo_no, vo_type (addition/omission/rate_change/extra_item), scope_change_request, contract_value_impact
(signed), time_impact_days, status, revised_contract_value`. Lines: `action (add/omit/rate_change/
new_item), boq_line, new_item_payload, quantity, rate, amount, applied`.

**Layout.** VO list → line editor (per-action forms, like the scope CR line editor) + impact summary
(value/time). `SignatoryTimeline`.

**Workflow.** `draft → submitted → under_review → approved → implemented`. On approval (atomic):
`contract_value += impact`, BOQ lines updated, lines `applied`, `revised_contract_value` recorded.

**User walkthrough.** Acme adds extra piling (+BD 500k) → VO with an `add`/`rate_change` line → Submit
→ approve → contract value becomes 10.5M, BOQ quantities lift, the measurement cap rises.

**Insights & links.** VO → its scope CR (`EntityLink`); revised value flows into the WIP report;
follow-up budget revision via Budget rolling-forecast recompute.

---

## Screen F — Subcontracts & Site Execution

**Subcontracts** (`construction-contract`): `/construction/subcontract-packages/`, `/work-orders/`,
`/material-to-sc/`. Package (supplier, value, retention/advance, status draft→awarded→active→closed) ·
**Award** (records committed cost → WIP report `committed_costs`) · Work Order **Issue** · material
issued to SC (recovered on RA bills). Layout: packages list → BOQ lines (sub_rate vs client_rate
margin) + work orders.

**Site execution** (`construction-site`, no GL): `/construction/{dpr,equipment-logs,
material-reconciliations,productivity-norms}/`.
- **DPR** (Daily Progress Report) + lines: site diary, weather + `weather_lost_hours` (→ auto Phase-4
  `DelayEvent(delay_type='weather')` on submit), labour/equipment/work-done/material lines. Status
  draft→submitted→approved.
- **Equipment logs**: working/idle/breakdown hours (utilisation %), fuel, hire.
- **Material reconciliation**: theoretical vs issued vs consumed → wastage % + value.
- **Productivity norms**: expected vs measured crew output.

**Layout.** Each a `SmartTableSection`; DPR has a richer day-detail form. A small site dashboard
(equipment utilisation, wastage, weather-lost-hours trend) is a nice embedded insight.

**User walkthrough.** Site engineer files today's DPR (rain, 4 lost hours) → a weather DelayEvent
appears on the Forecast tab. Logs the crane (6h working/2h idle). Reconciles cement (3% wastage).

**Insights & links.** DPR weather → Forecast DelayEvent (`EntityLink`); measurements/productivity tie
to BOQ lines; equipment/wastage feed site analytics.

---

## Components delivered in this area
`GLPreviewPanel` (Dr/Cr preview before certify/post — reused by IPC, RA bill, WIP relief, POC). Reuse
`SignatoryTimeline`, `StatusBadge`, `EntityLink`, chart.js wrappers. See `00 §7`.
