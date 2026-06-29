# TCL ERP — Developer Documentation

> Living documentation for the TCL ERP backend (Django + DRF).
> Start here, then jump into the module you are working on.

---

## How to use these docs

Each module doc is written so a developer **new to that area can start working** from it:
it explains the business purpose (user stories), the data model, the end-to-end
workflow (with flowcharts), every status transition, all validations, and the API surface.

| Module | Doc | Status |
|--------|-----|--------|
| **Accounting** (core: COA, journals, fiscal calendar, posting engine, sub-ledger, tax) | [accounting/README.md](accounting/README.md) | ✅ current |
| ↳ Company onboarding & setup checklist (read first) | [accounting/company_onboarding/onboarding_setup.md](accounting/company_onboarding/onboarding_setup.md) | ✅ current |
| ↳ Module integration map (where each module's GL accounts are set) | [accounting/module_integration/accounting_integration_map.md](accounting/module_integration/accounting_integration_map.md) | ✅ current |
| ↳ Chart of Accounts (single & multi-COA) | [accounting/chart_of_accounts/coa_workflow.md](accounting/chart_of_accounts/coa_workflow.md) | ✅ current |
| ↳ Fiscal calendar (year/period open-close-lock) | [accounting/fiscal_calendar/fiscal_calendar_workflow.md](accounting/fiscal_calendar/fiscal_calendar_workflow.md) | ✅ current |
| ↳ Journals & Vouchers (manual entry lifecycle) | [accounting/journals_and_vouchers/journal_voucher_workflow.md](accounting/journals_and_vouchers/journal_voucher_workflow.md) | ✅ current |
| ↳ Posting Engine (double-entry, reversal) | [accounting/posting_engine/posting_engine.md](accounting/posting_engine/posting_engine.md) | ✅ current |
| ↳ Subsidiary ledger (AP/AR tagging) | [accounting/subsidiary_ledger/subsidiary_ledger_workflow.md](accounting/subsidiary_ledger/subsidiary_ledger_workflow.md) | ✅ current |
| ↳ Tax codes (Input VAT / Withholding AIT) | [accounting/tax_management/tax_code_workflow.md](accounting/tax_management/tax_code_workflow.md) | ✅ current |
| ↳ GL / Trial-Balance reporting | [accounting/reporting/gl_tb_reporting.md](accounting/reporting/gl_tb_reporting.md) | ✅ current |
| **Procurement** (Requisition → RFQ → PO → Payable → Debit Note → Vendor Bill) | [procurement/README.md](procurement/README.md) | ✅ current |
| ↳ Requisition → Raised-for-PO | [procurement/requisition_to_po/requisition_raised_for_po_workflow.md](procurement/requisition_to_po/requisition_raised_for_po_workflow.md) | ✅ current |
| ↳ RFQ → Supplier Quotation → Comparative Statement | [procurement/quotation/rfq_quotation_comparison_workflow.md](procurement/quotation/rfq_quotation_comparison_workflow.md) | ✅ current |
| ↳ Purchase Order | [procurement/purchase_order/purchase_order_workflow.md](procurement/purchase_order/purchase_order_workflow.md) | ✅ current |
| ↳ Purchase Payable (AP subledger) | [procurement/purchase_payable/purchase_payable_workflow.md](procurement/purchase_payable/purchase_payable_workflow.md) | ✅ current |
| ↳ Purchase Debit Note | [procurement/purchase_debit_note/purchase_debit_note_workflow.md](procurement/purchase_debit_note/purchase_debit_note_workflow.md) | ✅ current |
| ↳ Vendor Bill / GRNI (3-way match) | [procurement/vendor_bill/vendor_bill_grni_workflow.md](procurement/vendor_bill/vendor_bill_grni_workflow.md) | ✅ current |
| ↳ Costing & Tax (tax codes, AIT, dynamic landed cost) | [procurement/costing_and_tax/costing_tax_framework.md](procurement/costing_and_tax/costing_tax_framework.md) | ✅ current |
| ↳ Terms & Conditions · Transaction Log | [procurement/terms_and_conditions/terms_and_conditions_workflow.md](procurement/terms_and_conditions/terms_and_conditions_workflow.md) · [procurement/transaction_log/transaction_log_workflow.md](procurement/transaction_log/transaction_log_workflow.md) | ✅ current |
| ↳ Cross-module integration map | [procurement/module_integration/procurement_integration_map.md](procurement/module_integration/procurement_integration_map.md) | ✅ current |
| ↳ **Frontend build guide** | [procurement/frontend/README.md](procurement/frontend/README.md) | ✅ current |
| **Inventory** (Masters → GRN → QC → Stock) | [inventory_management/README.md](inventory_management/README.md) | ✅ current |
| ↳ Item master (UoM / category / sub-category / item) | [inventory_management/item_master/item_master_workflow.md](inventory_management/item_master/item_master_workflow.md) | ✅ current |
| ↳ Warehouse management (warehouse / bin) | [inventory_management/warehouse_management/warehouse_workflow.md](inventory_management/warehouse_management/warehouse_workflow.md) | ✅ current |
| ↳ Stock ledger, balances & valuation (IAS 2 WAVG) | [inventory_management/stock_management/stock_ledger_and_valuation.md](inventory_management/stock_management/stock_ledger_and_valuation.md) | ✅ current |
| ↳ Goods Receipt Note | [inventory_management/good_reciept_note/GRN_workflow.md](inventory_management/good_reciept_note/GRN_workflow.md) | ✅ current (receive-to-quarantine) |
| ↳ QC Inspection + Debit Note | [inventory_management/quality_control/qc_and_debit_note_workflow.md](inventory_management/quality_control/qc_and_debit_note_workflow.md) | ✅ current |
| ↳ Roadmap & cross-module integration (what's next) | [inventory_management/roadmap/inventory_roadmap_and_integration.md](inventory_management/roadmap/inventory_roadmap_and_integration.md) | 🗺️ planning |
| **Planning & Forecasting** (Portfolio→Program→Project, scope, WBS, scheduling, calendars, resources, budgets, forecasting, risk, stakeholders, quality, dashboards, reporting, AI forecast, **construction & WIP**) | [planning_and_forecasting/README.md](planning_and_forecasting/README.md) | ✅ **Phases 1–11 complete** |
| ↳ Calendars (working-time + calendar-aware date math) | [planning_and_forecasting/calendars/calendar_workflow.md](planning_and_forecasting/calendars/calendar_workflow.md) | ✅ current |
| ↳ Project Definition (Portfolio→Program→Project, reference data, planning profile) | [planning_and_forecasting/project_definition/project_definition_workflow.md](planning_and_forecasting/project_definition/project_definition_workflow.md) | ✅ current |
| ↳ Scope Management (baselines, deliverables, scope items, change requests) | [planning_and_forecasting/scope_management/scope_workflow.md](planning_and_forecasting/scope_management/scope_workflow.md) | ✅ current |
| ↳ WBS & Scheduling (schedule, task tree, dependencies, baseline & variance) | [planning_and_forecasting/wbs_scheduling/wbs_scheduling_workflow.md](planning_and_forecasting/wbs_scheduling/wbs_scheduling_workflow.md) | ✅ current |
| ↳ Resource Planning — Core (resources, teams, skills, rates) | [planning_and_forecasting/resource_planning/resource_core_workflow.md](planning_and_forecasting/resource_planning/resource_core_workflow.md) | ✅ current |
| ↳ Resource Planning — Availability (per-day availability, leave/shift sync) | [planning_and_forecasting/resource_planning/availability_workflow.md](planning_and_forecasting/resource_planning/availability_workflow.md) | ✅ current |
| ↳ Resource Planning — Allocation & Capacity (assignments, capacity, conflicts) | [planning_and_forecasting/resource_planning/allocation_capacity_workflow.md](planning_and_forecasting/resource_planning/allocation_capacity_workflow.md) | ✅ current |
| ↳ Resource Planning — Optimisation (heuristic recommendations, levelling) | [planning_and_forecasting/resource_planning/optimisation_workflow.md](planning_and_forecasting/resource_planning/optimisation_workflow.md) | ✅ current |
| ↳ Budget Planning — Authoring (budgets, versions, lines, categories, allocations) | [planning_and_forecasting/budget_planning/budget_authoring_workflow.md](planning_and_forecasting/budget_planning/budget_authoring_workflow.md) | ✅ current |
| ↳ Budget Planning — Approval & Freeze (signatory, baseline) | [planning_and_forecasting/budget_planning/budget_approval_workflow.md](planning_and_forecasting/budget_planning/budget_approval_workflow.md) | ✅ current |
| ↳ Budget Planning — Cost Loading & Variance (BOQ/resource load, GL actuals) | [planning_and_forecasting/budget_planning/budget_variance_workflow.md](planning_and_forecasting/budget_planning/budget_variance_workflow.md) | ✅ current |
| ↳ Budget Planning — Cashflow & Forecast (time-phased cashflow, rolling EAC/ETC) | [planning_and_forecasting/budget_planning/budget_cashflow_forecast_workflow.md](planning_and_forecasting/budget_planning/budget_cashflow_forecast_workflow.md) | ✅ current |
| ↳ Schedule Forecast — CPM / PERT (critical path, float, write-back) | [planning_and_forecasting/schedule_forecast/cpm_workflow.md](planning_and_forecasting/schedule_forecast/cpm_workflow.md) | ✅ current |
| ↳ Schedule Forecast — EVM (SPI/CPI/EAC + earned-schedule, `ForecastSnapshot`) | [planning_and_forecasting/schedule_forecast/evm_workflow.md](planning_and_forecasting/schedule_forecast/evm_workflow.md) | ✅ current |
| ↳ Schedule Forecast — Prediction & Burn (completion strategies, burn-down/up, milestone slip) | [planning_and_forecasting/schedule_forecast/forecasting_workflow.md](planning_and_forecasting/schedule_forecast/forecasting_workflow.md) | ✅ current |
| ↳ Schedule Forecast — Reschedule & Delays (auto-reschedule + DelayEvent) | [planning_and_forecasting/schedule_forecast/reschedule_delay_workflow.md](planning_and_forecasting/schedule_forecast/reschedule_delay_workflow.md) | ✅ current |
| ↳ Schedule Forecast — Monte-Carlo (async simulation, P10/P50/P80/P90 + criticality) | [planning_and_forecasting/schedule_forecast/simulation_workflow.md](planning_and_forecasting/schedule_forecast/simulation_workflow.md) | ✅ current |
| ↳ Risk Management — Register & Scoring (configurable matrix, taxonomy, risk register + scoring) | [planning_and_forecasting/risk_management/risk_register_workflow.md](planning_and_forecasting/risk_management/risk_register_workflow.md) | ✅ current |
| ↳ Risk Management — Responses, Escalation & Approval (responses, escalation trail, signatory acceptance/sign-off) | [planning_and_forecasting/risk_management/risk_response_escalation_workflow.md](planning_and_forecasting/risk_management/risk_response_escalation_workflow.md) | ✅ current |
| ↳ Risk Management — Matrix, Heatmap, Exposure & Impact (analytics + Phase-4 DelayEvent injection) | [planning_and_forecasting/risk_management/risk_analytics_impact_workflow.md](planning_and_forecasting/risk_management/risk_analytics_impact_workflow.md) | ✅ current |
| ↳ Risk Management — Issues, Logs, RCA & Lessons (issue register, scope logs, RCA, lessons library) | [planning_and_forecasting/risk_management/issue_log_rca_lessons_workflow.md](planning_and_forecasting/risk_management/issue_log_rca_lessons_workflow.md) | ✅ current |
| ↳ Stakeholder Management — Register & Matrix (register, influence/interest quadrant, engagement gap) | [planning_and_forecasting/stakeholder_management/stakeholder_register_workflow.md](planning_and_forecasting/stakeholder_management/stakeholder_register_workflow.md) | ✅ current |
| ↳ Stakeholder Management — Comments, Mentions & Notifications (generic `pf/...` backbone) | [planning_and_forecasting/stakeholder_management/comments_notifications_workflow.md](planning_and_forecasting/stakeholder_management/comments_notifications_workflow.md) | ✅ current |
| ↳ Stakeholder Management — Communication Plan & Dispatch (plans, activities, Celery dispatch) | [planning_and_forecasting/stakeholder_management/communication_plan_workflow.md](planning_and_forecasting/stakeholder_management/communication_plan_workflow.md) | ✅ current |
| ↳ Stakeholder Management — Meetings & Decision Log (meetings, action items, decision signatory) | [planning_and_forecasting/stakeholder_management/meetings_decisions_workflow.md](planning_and_forecasting/stakeholder_management/meetings_decisions_workflow.md) | ✅ current |
| ↳ Stakeholder Management — Document Review, E-Signatures & Escalation (multi-signer sign-off, escalations) | [planning_and_forecasting/stakeholder_management/document_review_escalation_workflow.md](planning_and_forecasting/stakeholder_management/document_review_escalation_workflow.md) | ✅ current |
| ↳ Quality Planning — Standards, Plans & Acceptance Gate (standards, quality plans, acceptance criteria gating Phase-1) | [planning_and_forecasting/quality_planning/quality_plan_acceptance_workflow.md](planning_and_forecasting/quality_planning/quality_plan_acceptance_workflow.md) | ✅ current |
| ↳ Quality Planning — Defect Register & State Machine (defects, lifecycle, auto-escalation, RCA reuse) | [planning_and_forecasting/quality_planning/defect_register_workflow.md](planning_and_forecasting/quality_planning/defect_register_workflow.md) | ✅ current |
| ↳ Quality Planning — Inspection & Test Plans + Execution (plans/items/cases, executions, inventory QC link, auto-defect) | [planning_and_forecasting/quality_planning/inspection_test_workflow.md](planning_and_forecasting/quality_planning/inspection_test_workflow.md) | ✅ current |
| ↳ Quality Planning — QA/QC Checklists (templates, scored runs, auto-defect) | [planning_and_forecasting/quality_planning/checklist_workflow.md](planning_and_forecasting/quality_planning/checklist_workflow.md) | ✅ current |
| ↳ Quality Planning — NCR · CAPA · Audit Findings (signatory disposition/closure, CAPA, audit findings) | [planning_and_forecasting/quality_planning/ncr_capa_audit_workflow.md](planning_and_forecasting/quality_planning/ncr_capa_audit_workflow.md) | ✅ current |
| ↳ Quality Planning — KPIs, Celery & Cross-Phase (QualityKPISnapshot, material-QC blend, CoNC surface) | [planning_and_forecasting/quality_planning/quality_kpis_workflow.md](planning_and_forecasting/quality_planning/quality_kpis_workflow.md) | ✅ current |
| ↳ Dashboard Engine — RAG Thresholds & Health (DashboardKPISnapshot read-model, KPIThresholdConfig, pure health engine) | [planning_and_forecasting/pf_dashboard/thresholds_health_workflow.md](planning_and_forecasting/pf_dashboard/thresholds_health_workflow.md) | ✅ current |
| ↳ Dashboard Engine — KPI Assembly & Project Snapshot (facts-first bundle, cache-first reads) | [planning_and_forecasting/pf_dashboard/kpi_assembly_workflow.md](planning_and_forecasting/pf_dashboard/kpi_assembly_workflow.md) | ✅ current |
| ↳ Dashboard Engine — Program & Portfolio Roll-up (pure rollup, portfolio RAG grid) | [planning_and_forecasting/pf_dashboard/rollup_workflow.md](planning_and_forecasting/pf_dashboard/rollup_workflow.md) | ✅ current |
| ↳ Dashboard Engine — Domain Cockpits & Drill-down (financial/risk-quality/resource/forecast + widget registry) | [planning_and_forecasting/pf_dashboard/cockpits_drilldown_workflow.md](planning_and_forecasting/pf_dashboard/cockpits_drilldown_workflow.md) | ✅ current |
| ↳ Dashboard Engine — Configurable Dashboards & Export (DashboardDefinition/Widget, json/csv export) | [planning_and_forecasting/pf_dashboard/definitions_export_workflow.md](planning_and_forecasting/pf_dashboard/definitions_export_workflow.md) | ✅ current |
| ↳ Dashboard Engine — Refresh (scheduled/manual/event-driven Celery refresh) | [planning_and_forecasting/pf_dashboard/refresh_workflow.md](planning_and_forecasting/pf_dashboard/refresh_workflow.md) | ✅ current |
| ↳ Reporting Engine — Declarative Framework & Registry (ReportDefinition registry, ReportRunner, ReportSnapshot, json/csv export) | [planning_and_forecasting/reporting/reporting_framework_workflow.md](planning_and_forecasting/reporting/reporting_framework_workflow.md) | ✅ current |
| ↳ Reporting Engine — Async Materialisation & Multi-Format Export (Celery run_report_async, xlsx/pdf, export log) | [planning_and_forecasting/reporting/async_export_workflow.md](planning_and_forecasting/reporting/async_export_workflow.md) | ✅ current |
| ↳ Reporting Engine — Scheduled Delivery (ReportSchedule cron → django_celery_beat, run_scheduled_report, notify) | [planning_and_forecasting/reporting/scheduling_delivery_workflow.md](planning_and_forecasting/reporting/scheduling_delivery_workflow.md) | ✅ current |
| ↳ Reporting Engine — Providers: Executive/Planning/Progress (14 fact-reshape report providers) | [planning_and_forecasting/reporting/providers_executive_planning_progress_workflow.md](planning_and_forecasting/reporting/providers_executive_planning_progress_workflow.md) | ✅ current |
| ↳ Reporting Engine — Providers: Financial/Resource (9 budget/resource report providers) | [planning_and_forecasting/reporting/providers_financial_resource_workflow.md](planning_and_forecasting/reporting/providers_financial_resource_workflow.md) | ✅ current |
| ↳ Reporting Engine — Providers: Risk/Quality/Forecast/KPI + full 77-report catalogue (Phase 9 complete) | [planning_and_forecasting/reporting/providers_risk_quality_forecast_kpi_workflow.md](planning_and_forecasting/reporting/providers_risk_quality_forecast_kpi_workflow.md) | ✅ current |
| ↳ AI Forecast Engine — Feature Store & Config (feature sets, model-registry swap, alert rules; ML = seam only) | [planning_and_forecasting/ai_forecast/feature_store_config_workflow.md](planning_and_forecasting/ai_forecast/feature_store_config_workflow.md) | 🛠️ Phase 10 Chunk 1 |
| ↳ AI Forecast Engine — FeatureBuilder (auto-collects module facts into the feature store; no manual entry) | [planning_and_forecasting/ai_forecast/feature_builder_workflow.md](planning_and_forecasting/ai_forecast/feature_builder_workflow.md) | 🛠️ Phase 10 Chunk 2 |
| ↳ AI Forecast Engine — Strategies, Explainability & ML Seam (9 statistical strategies; ML = not implemented yet) | [planning_and_forecasting/ai_forecast/strategies_explainability_workflow.md](planning_and_forecasting/ai_forecast/strategies_explainability_workflow.md) | 🛠️ Phase 10 Chunk 3 |
| ↳ AI Forecast Engine — Prediction Workflow (resolve→collect→predict→supersede; immutable, explainable, advisory) | [planning_and_forecasting/ai_forecast/prediction_workflow.md](planning_and_forecasting/ai_forecast/prediction_workflow.md) | 🛠️ Phase 10 Chunk 4 |
| ↳ AI Forecast Engine — Insights, Alerts & Executive Summary (early-warning rules, HRM notify, summary) | [planning_and_forecasting/ai_forecast/insights_alerts_workflow.md](planning_and_forecasting/ai_forecast/insights_alerts_workflow.md) | ✅ Phase 10 Chunk 5 |
| ↳ AI Forecast Engine — Accuracy/Drift Loop & Integration (PredictionAccuracy, drift insight, report providers, acceptance) | [planning_and_forecasting/ai_forecast/accuracy_integration_workflow.md](planning_and_forecasting/ai_forecast/accuracy_integration_workflow.md) | ✅ Phase 10 complete |
| ↳ **Construction Contract & Site Execution** (contracts, BOQ measurement, IPC billing, variation orders, subcontract RA bills, site execution; GL via PostingEngine) | [planning_and_forecasting/construction/README.md](planning_and_forecasting/construction/README.md) | ✅ Phase 11 complete |
| ↳ **Work In Progress (WIP)** (project-cost subledger, WIP relief, POC revenue recognition, revised-estimate methods, WIP report) | [planning_and_forecasting/wip/README.md](planning_and_forecasting/wip/README.md) | ✅ Phase 11 complete |
| **Asset Management** (depreciation) | [asset-management/asset_depreciation_module.md](asset-management/asset_depreciation_module.md) | ✅ |
| **Bank & Treasury** (accounts, payments, receipts, cheques, reconciliation) | [bank_treasury/README.md](accounting/bank_treasury/README.md) | ✅ current (Phase 1 + cheques) |
| ↳ Bank Transaction engine | [bank_treasury/bank_transactions/bank_transaction_engine.md](accounting/bank_treasury/bank_transactions/bank_transaction_engine.md) | ✅ current |
| ↳ Payments (AP-integrated, maker-checker) | [bank_treasury/payments/payment_workflow.md](accounting/bank_treasury/payments/payment_workflow.md) | ✅ current |
| ↳ Receipts (customer / advance / deposit) | [bank_treasury/receipts/receipt_workflow.md](accounting/bank_treasury/receipts/receipt_workflow.md) | ✅ current |
| ↳ Cheque management (two-stage clearing) | [bank_treasury/cheque_management/cheque_two_stage_workflow.md](accounting/bank_treasury/cheque_management/cheque_two_stage_workflow.md) | ✅ current |
| ↳ Bank reconciliation (import + match + close) | [bank_treasury/bank_reconciliation/reconciliation_workflow.md](accounting/bank_treasury/bank_reconciliation/reconciliation_workflow.md) | ✅ current |
| ↳ Electronic banking (EFT files + settlement) | [bank_treasury/electronic_banking/electronic_banking_workflow.md](accounting/bank_treasury/electronic_banking/electronic_banking_workflow.md) | ✅ current |
| ↳ Cash management (positions, restricted cash) | [bank_treasury/cash_management/cash_management_workflow.md](accounting/bank_treasury/cash_management/cash_management_workflow.md) | ✅ current |
| ↳ Treasury management (FD/TBILL/bond/MM) | [bank_treasury/treasury_management/treasury_workflow.md](accounting/bank_treasury/treasury_management/treasury_workflow.md) | ✅ current |
| ↳ Loan management (schedule, accrual, repay) | [bank_treasury/loan_management/loan_workflow.md](accounting/bank_treasury/loan_management/loan_workflow.md) | ✅ current |
| ↳ Trade finance (LC + Bank Guarantee) | [bank_treasury/trade_finance/lc_bg_workflow.md](accounting/bank_treasury/trade_finance/lc_bg_workflow.md) | ✅ current |
| ↳ Cash forecasting | [bank_treasury/cash_forecasting/cash_forecasting_workflow.md](accounting/bank_treasury/cash_forecasting/cash_forecasting_workflow.md) | ✅ current |
| ↳ FX revaluation | [bank_treasury/fx_management/fx_revaluation_workflow.md](accounting/bank_treasury/fx_management/fx_revaluation_workflow.md) | ✅ current |
| ↳ Bank & Treasury reporting | [bank_treasury/reporting/reporting.md](accounting/bank_treasury/reporting/reporting.md) | ✅ current |
| **Signatory Layer** (approval engine) | [system_manager/signatory_layer/models/documentation_signatory_models.md](system_manager/signatory_layer/models/documentation_signatory_models.md) | ✅ |

---

## The big picture — Procure-to-Pay (P2P)

```mermaid
flowchart LR
    REQ[Requisition] --> RPO[Requisition\nRaised For PO]
    RPO -->|optional| RFQ[RFQ → Supplier\nQuotations → CS]
    RPO --> PO[Purchase Order]
    RFQ --> PO
    PO --> GRN[Goods Receipt\nNote]
    GRN -->|all received qty| QUAR[(QUARANTINE\nstock)]
    QUAR --> QC[QC Inspection]
    QC -->|accept| AVAIL[(AVAILABLE\nstock)]
    QC -->|reject/return| DN[Debit Note]
    QC -->|reject/scrap| DN
    GRN --> PAY[Purchase Payable\nDr Inventory / Cr GR-IR Clearing]
    DN -->|reduces| PAY
    PO --> BILL[Vendor Bill / GRNI\n3-way match]
    GRN --> BILL
    BILL -->|Dr Clearing+VAT / Cr Real AP+AIT+PPV| AP[(Accounts\nPayable)]
    PAY -.clears.-> BILL
```

The chain spans three Django app groups:
- **`requisition_management`** — what a site/department needs.
- **`procurement`** — sourcing & buying (RFQ, PO, payable, debit note).
- **`inventory_management`** — receiving, quality control and stock valuation.
- **`accounting`** — every financial effect posts a balanced GL journal.
- **`system_manager.signatory_layer`** — the shared multi-layer approval engine that
  drives every "submit for approval → approve/reject" transition.

---

## Conventions used across these docs

- **Flowcharts** use [Mermaid](https://mermaid.js.org/) (`flowchart` / `stateDiagram-v2`)
  so they render on GitHub/VS Code and stay diffable. State machines also appear as
  plain text for quick scanning.
- **Status names** are written exactly as the `TextChoices` values in code
  (e.g. `PENDING_APPROVAL`), so you can grep them.
- **File references** are relative paths from the repo root.
- **User story** blocks (`> _As a …, I want … so that …_`) anchor each feature to its
  business intent.

---

## 📌 Maintaining this documentation (read before editing)

These docs are **updated frequently** and intentionally kept close to the code. When you
change a workflow, status, validation, or endpoint, update the relevant doc **in the same PR**.

**Update checklist**
1. Find the module doc (table above). Each feature section is self-contained.
2. Update: the **state machine**, the **validations table**, the **flowchart**, and the
   **API table** if any of them changed.
3. If you add/rename a `TextChoices` value, search the doc for the old value and replace it.
4. Bump the **`Last reviewed`** line at the top of the file to today's date and the branch.
5. Keep the **"What's NOT built yet / TODO"** section honest — it tells the next dev where the edges are.
6. If you deprecate a flow, **don't delete it** — move it under a `### Legacy` heading and
   say what replaced it (see the GRN doc's legacy inspection note for the pattern).

**Where the source of truth lives** (so docs can be re-derived):
- Status enums → each app's `models.py` (`*Status` / `*Choices` classes).
- Business rules → the `utils/` service classes (the doc names them per feature).
- Approval wiring → `system_manager/signatory_layer/erp_signatory_approval/utils.py`
  (the `post_signatory_approval_business_logic` / `..._reject_...` / `get_main_status` dispatch maps).
- Endpoints → each app's `urls.py` + `views/`.
