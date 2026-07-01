# Planning & Forecasting — Synthetic Data Seeding

This folder documents the synthetic-but-realistic dataset seeded **through the live REST APIs**
into the running ERP server, so the finished Planning & Forecasting frontend can be seen working
with data across all 11 phases.

- **Target:** `NEXORA_ERP_TEST` (the DB the running server on `:4000` uses).
- **Company:** Tanvir Constructions Limited.
- **Projects (full depth, all 11 phases):** Jalshiri Bridge (`JAL10193`), Padma Bypass (`PAD10194`), Shadhinata Tower 2 (`SHA0188`), under one Portfolio → Program.
- **All synthetic rows are prefixed `PF-SEED`** for easy identification and cleanup.

## Documents (read in order)
1. [00_setup_and_auth.md](00_setup_and_auth.md) — servers, auth, the test-DB fact, superuser bypass, Celery worker, and every prerequisite/config created (incl. the one-line backend notification-dict fix).
2. [00b_prerequisites_signatory_engines.md](00b_prerequisites_signatory_engines.md) — the 13 signatory engines + layers (admin approver TCL99999) that gate scope/budget/decision/NCR/construction/WIP.
3. [01_tier1_structure.md](01_tier1_structure.md) — Portfolio → Program → projects, BU/category/goal, planning profiles + goal alignment, template.
4. [02_tier1_calendars_scope_schedule.md](02_tier1_calendars_scope_schedule.md) — calendar, scope baselines (submitted → approved → frozen), WBS/schedule (tasks → deps → milestones → progress → baseline).
5. [03_tier2_resources_budget.md](03_tier2_resources_budget.md) — resources/skills/rates/teams/assignments; budgets (lines → submit → approve → freeze → cashflow → rolling forecast).
6. [04_tier3_forecast_risk_stakeholder_quality.md](04_tier3_forecast_risk_stakeholder_quality.md) — CPM/EVM/prediction/burn/Monte-Carlo/delays; risk register/responses/issues/lessons; stakeholders/meetings/decisions/escalations; quality defects/inspections/NCR/KPIs.
7. [05_tier4_dashboard_reporting_ai.md](05_tier4_dashboard_reporting_ai.md) — cockpit refresh/KPI snapshots; 8 report snapshots across categories; AI predictions (9 targets × 3 projects).
8. [06_tier5_construction_wip.md](06_tier5_construction_wip.md) — contract → milestones → measurements → IPC → revenue recognition (posted) → subcontract/WO/RA → VO → site (recon/equipment/DPR/norm) → WIP relief (posted).
9. [ZZ_verification.md](ZZ_verification.md) — live entity counts per phase, the GL postings that hit the ledger, read-endpoint checks, and the **known gaps** (with reasons).

## Scope decisions (user-approved)
- **Scale:** a small portfolio of 2–3 real projects taken full-depth (populated rollups + varied RAG without an enormous runtime).
- **GL depth:** full best-effort posting — revenue recognition and WIP relief post real journal entries; IPC/RA reach certified/posted-to-AP. Remaining cash-settlement steps are documented gaps in `ZZ_verification.md`.

## Re-running
The orchestrator (a `requests`-based Python package run with the ERP venv) is **idempotent and resumable**:
a JSON state file maps each logical record to its created id, so re-runs skip what already succeeded and
retry only what failed. Async work (AI predictions, Monte-Carlo) requires the Celery worker described in
`00_setup_and_auth.md`.

## Cleaning up the synthetic data
Every seeded row carries a `PF-SEED` prefix in its name/code/number (or is reachable from a PF-SEED parent),
so it can be filtered and removed per-model without touching real data.
