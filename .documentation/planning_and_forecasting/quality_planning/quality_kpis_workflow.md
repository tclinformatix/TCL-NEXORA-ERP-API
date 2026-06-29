# Quality Planning — KPIs, Celery & Cross-Phase Surfaces

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-23
**Apps:** `project_management.planning_and_forecasting` (Phase 7, Part 6), reading
`inventory_management.quality_control` (material QC by project, read-only), with hand-offs to
`audit`, `permission_manager`, Celery.

> _As an executive I want materialised quality KPIs per company/project — defect density, NCR/CAPA
> closure, first-pass yield, rework %, and an inspection pass-rate that blends project inspections
> with the material QC that already happened in inventory — refreshed on a schedule._

This part completes Phase 7.

---

## 1. Data model — `QualityKPISnapshot`

`company`, `project` (null = company-wide), `as_of_date`, and the metrics: `open_defects`,
`critical_defects`, `ncr_count`, `defect_density`, `ncr_closure_rate`, `capa_closure_rate`,
`first_pass_yield`, `rework_pct`, `inspection_pass_rate`, `cost_of_nonconformance`, `computed_at`.
Unique per `(company, project, as_of_date)`.

---

## 2. Computation

`engine_core/quality/kpis.py::compute_quality_kpis(counts)` is ORM-free — it turns raw counts into
the derived ratios (all division-guarded). The **Utils layer** (`QualityKPIUtils._gather_counts`,
a staticmethod so the Celery task can reuse it) gathers the counts company-scoped + as-of-dated, and
rolls up **material QC by project** from inventory:

```mermaid
flowchart LR
    subgraph Project quality
      D[Defects] --> C[counts]
      N[NCRs] --> C
      A[CAPAs] --> C
      I[Inspections] --> C
    end
    subgraph Inventory (read-only)
      QC[QCInspection] -->|grn → PO → requisition → project| M[material total/passed]
    end
    M --> C
    C --> E[compute_quality_kpis - pure]
    E --> S[(QualityKPISnapshot)]
```

- **`inspection_pass_rate`** blends project `Inspection` passes (`accepted`/`accepted_with_remarks`)
  with material `QCInspection` (APPROVED) rolled up for the project via
  `grn → purchase_order → requisition → requisition_no → project` (best-effort, advisory).
- **`defect_density`** = total defects per inspection (proxy for output volume), else the raw count.
- **`cost_of_nonconformance`** = Σ `NCR.cost_of_nonconformance` — a **read-only** exposure surface
  for Phase 3 / dashboards. Quality never writes budget tables (mirrors the Phase-5 risk rule).

---

## 3. Celery (`tasks.py`)

- **`quality_kpi_snapshot_task(company_id=None, as_of=None)`** — materialises a company-wide snapshot
  + one per active project (project-scoped material QC rollup) via the pure engine.
- **`quality_overdue_reminder_task(as_of=None)`** — flags overdue CAPAs (`due_date` past, not
  verified/closed) as `overdue` and notifies their owner; notifies assignees of overdue open
  defects. Best-effort via `dispatch_notification` (Phase 6 helper).

Wire both to `django_celery_beat` when desired.

---

## 4. Cross-phase

- **Phase 3** reads the cost-of-nonconformance surface (`quality/kpis/cost-of-nonconformance`); no
  budget writes.
- **Phase 5** — `NCRUtils.close` returns `prompt_lesson` for major+ NCRs, prompting a
  `LessonLearned` capture via the existing Phase-5 lessons library.

---

## 5. APIs (slug `quality-planning`)

| Method | Path | Action |
|---|---|---|
| GET | `quality/kpis/fetch-kpis?company_id=&project=&as_of=` | list snapshots |
| POST | `quality/kpis/compute` (perm `update`) | compute + persist a snapshot (returns `raw_counts`) |
| GET | `quality/kpis/cost-of-nonconformance?company_id=&project=` | read-only CoNC exposure |

---

## 6. Tests
`test_quality_kpis.py`: pure engine (ratios + material blend + div-guards), compute API (seeded data,
material QC mocked, blended pass-rate), CoNC read-only surface, and the overdue-reminder Celery task
(`.apply().get()`, HRM mocked). Migration `0030` — generated, not applied to dev.

---

### 🔧 Updating this doc
Changed a KPI formula, the material rollup path, or a Celery cadence? Update §2–§3 here and the parent
[README](../README.md). Source of truth: `engine_core/quality/kpis.py`, `quality_feature/utils.py`
(`QualityKPIUtils`), `tasks.py`.

---

## Models & key fields

`QualityKPISnapshot` (`models/quality.py`) — `company`, `project`, `as_of_date`, `open_defects`, `critical_defects`, `ncr_count`, `defect_density`, `ncr_closure_rate`, `capa_closure_rate`, `first_pass_yield`, `rework_pct`, `inspection_pass_rate`, `cost_of_nonconformance`, `computed_at`.

## Utils & critical functions

- **`QualityKPIUtils`** — `compute` gathers company/as-of counts + **material QC by project** (inventory `QCInspection` via grn→PO→requisition→project, best-effort) → blended `inspection_pass_rate`; persists a snapshot. `cost-of-nonconformance` is a read-only surface for Phase 3 (no budget writes).
- **`engine_core/quality/kpis.py::compute_quality_kpis`** (pure) — divide-guarded ratios.
- **Celery (`tasks.py`):** `quality_kpi_snapshot_task`, `quality_overdue_reminder_task` (overdue CAPAs → 'overdue' + notify; overdue defects → notify).
