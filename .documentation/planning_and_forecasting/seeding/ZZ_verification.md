# Planning & Forecasting — Seeding Verification

_Generated 2026-07-01. Counts are live from `NEXORA_ERP_TEST` (the running server's DB)._

## What was seeded (per phase) — entity counts

| Entity | Count | Phase / screen it backs |
|---|---|---|
| Portfolio (PF-SEED) | 1 | Structure · Cockpit |
| Program | 1 | Structure · Cockpit |
| Projects attached (ProgramProject) | 3 | Structure hierarchy |
| Strategic goals | 2 | Structure · Overview alignment |
| Calendar (6-day + holidays + shift) | 1 | Calendars |
| Scope baselines **frozen** | 3 | Scope (approved → frozen) |
| Deliverables | 9 | Scope |
| Schedule tasks (WBS) | 27 | WBS / Gantt |
| Task dependencies | 15 | Gantt / network |
| Milestones | 6 | Schedule |
| Resources | 4 | Resource pool |
| Resource assignments | 6 | Allocation |
| Budget versions **baseline (frozen)** | 3 | Budget |
| Budget lines | 15 | Budget |
| Forecast snapshots (EVM) | 3 | Forecast · EVM |
| Risks | 9 | Risk register / heatmap |
| Risk responses | 3 | Risk |
| Issues | 3 | Risk · issues |
| Stakeholders | 9 | Stakeholder matrix |
| Meetings | 3 | Stakeholder |
| Decision logs **approved** | 3 | Stakeholder (signatory) |
| Defects | 6 | Quality |
| NCRs | 3 | Quality |
| Dashboard KPI snapshots | 6 | Cockpit (project scope) |
| Report snapshots | 8 | Reporting (8 categories) |
| AI predictions **active** | 27 | AI tab (9 targets × 3 projects) |
| Contract **active** | 1 | Construction contracts |
| Contract milestones | 3 | Construction |
| Work measurements (BOQ) | 3 | Measurement |
| IPC (certified) | 1 | Client billing |
| Revenue recognition **posted (GL)** | 1 | POC revenue |
| Variation order (approved) | 1 | VO |
| Subcontract package | 1 | Subcontracts |
| Subcontractor RA bill (posted-to-AP) | 1 | RA billing |
| Daily progress report | 1 | Site execution |
| WIP entries | 3 | WIP ledger |
| WIP relief document **approved (Dr COGS/Cr WIP)** | 1 | WIP relief |

## GL postings that actually hit the ledger
- **Revenue recognition** run → posted (POC revenue).
- **WIP relief** → approved → Dr COGS / Cr WIP.
- Contract / VO / IPC / RA bill reached **approved / certified / posted-to-AP** via the signatory engine (TCL99999 override).

## End-to-end read checks (non-empty)
- `dashboard/cockpit/kpis?scope_level=project&scope_ref=JAL10193` → KPI bundle (health = red/amber/green varied).
- `reports/{id}/get-snapshot` → 8 done snapshots across executive/financial/planning/progress/quality/resource/kpi/forecast.
- `ai/predictions/predictions?company_id=…` → 27 active predictions.
- `wip/wip-report?project_code=JAL10193` → 200 with contract value / billed / % complete.

## Known gaps (and why) — not seeded, with reasons
| Item | Reason | Nature |
|---|---|---|
| **Program / Portfolio cockpit rollup** | Backend bug: `engine_core/dashboard/rollup.py:84` `_merge_risk_trend` calls `.items()` on a list. Project-level cockpits work. | Backend bug |
| **NCR signatory disposition** | Backend bug: disposition flow calls `SystemManager._get_content_type("Non-Conformance Report")` (verbose name, not slug) → "Invalid model". NCR records themselves are created. | Backend bug |
| **AI early-warning Insights** (0) | No `AlertRule` rows configured, so no prediction breaches a rule. Predictions themselves are populated. | Config not seeded |
| **IPC bank receipt** | Needs a `TreasuryAccountingConfig` (treasury journals + GL accounts) for the company. IPC is **certified**; cash receipt deferred. | Accounting config |
| **RA bill cash payment** | `pay-ra-bill` requires a **released** payment (payment-management release workflow). RA is **posted-to-AP**. | Workflow |
| **WIP `fetch-balances` / `fetch-ledger`** | Read endpoints 500/400 on these param combos; `wip-report` works. | Backend read bug |

## How to re-run / extend
The orchestrator is idempotent — re-running skips successes and retries failures (state file keyed by logical name). All rows are tagged `PF-SEED…` for identification or cleanup.
