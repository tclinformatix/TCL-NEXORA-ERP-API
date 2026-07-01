# Resource Planning — Optimisation & Recommendations (Phase 2 · Part 4)

> 📍 **Navigation:** [↑ Planning & Forecasting module index](../README.md)

**Last reviewed:** 2026-06-19
**Feature slug:** `resource-planning` (domain action `optimise`)
**Base path:** `/api/project-management/resource-planning/recommendations/...`

> _As a planner I want the system to rank the best resources to staff a task (or a required
> skill) over a period — by availability, skill fit, cost and location — then accept a
> suggestion to create the assignment in one click._

Final part of the Resource Planning engine. Builds on Allocation
([allocation_capacity_workflow.md](allocation_capacity_workflow.md)).

---

## 1. Model

`ResourceRecommendation` — `task` (null), `required_skill` (null), `recommended_resource`,
`score` (0–1), `rationale` (JSON breakdown), `recommendation_type`
(assign/reallocate/level/hire/outsource), `status` (suggested/accepted/dismissed),
`generated_by` (heuristic/ml). The same rows are reused by AI (Phase 10) via `generated_by='ml'`.

---

## 2. Engine (`engine_core/optimization/recommend.py` + `leveling.py`)

Pure, behind a **Strategy interface** so an ML ranker can replace the heuristic without touching
the service or schema:

- `RecommendationStrategy` (interface) → `HeuristicStrategy` (default); `get_strategy(name)` registry.
- `recommend_resources(candidates, weights, strategy)` ranks `CandidateDTO`s → `RecommendationDTO`s.

**Heuristic score (0–1)** = weighted blend (defaults): availability `0.40` · skill `0.30` ·
cost `0.20` · location `0.10`:

- *availability fit* — free hours vs required hours (capped at 1)
- *skill fit* — proficiency 0–1 (1.0 when no skill required)
- *cost fit* — cheaper is better (inverse, normalised across candidates)
- *location fit* — 1.0 when the resource's home location matches the target

`level_resources(load_by_resource)` flags overloaded days and the slack days work could smooth
into (deterministic baseline; float-aware levelling coordinates with the Phase 4 CPM engine).

---

## 3. Flow

```mermaid
flowchart TD
    TASK[ScheduleTask] --> GEN[generate]
    SKILL[required Skill] --> GEN
    subgraph candidates [per candidate Resource]
      AVL[availability − hard demand → free hours]
      SK[ResourceSkill proficiency]
      RT[resolve_rate → cost]
      LOC[home location match]
    end
    candidates --> ENG[recommend_resources<br/>HeuristicStrategy]
    ENG --> REC[(ResourceRecommendation<br/>suggested, ranked by score)]
    REC -- accept --> ASG[ResourceAssignment soft] 
    REC -- dismiss --> DIS[dismissed]
```

1. **generate** builds candidate resources for the company (filtered to those holding the required
   skill), computes free hours / skill / cost / location, ranks them, and persists the top-N
   `suggested` recommendations (replacing any prior open suggestions for the same task/skill).
2. **accept** creates a soft `ResourceAssignment` for the task (reusing the allocation pipeline —
   cost resolution + conflict scan + audit) and marks the recommendation `accepted`.
3. **dismiss** marks it `dismissed`.

---

## 4. Endpoints

| Method | Path | Action |
|---|---|---|
| POST | `recommendations/generate` (`company`,`task`/`required_skill`,`from`,`to`,`required_hours`,`limit`) | rank & persist (domain `optimise`) |
| GET | `recommendations/fetch-recommendations?task=` or `?company_id=&status=` | list |
| POST | `recommendations/{id}/accept` | create assignment + mark accepted |
| POST | `recommendations/{id}/dismiss` | mark dismissed |
| history | `recommendations/get-recommendation-history`, `…-model-history` | audit |

Permissions: `resource-planning` view; **`optimise`** to generate; update to accept/dismiss.

---

## 5. Notes

- Recommendations are advisory read-models; only **accept** mutates state (via the standard
  assignment pipeline). Regenerating replaces prior `suggested` rows for the same scope but never
  touches `accepted`/`dismissed` history.
- The Strategy registry (`get_strategy`) is the Phase 10 hook: register an ML strategy and switch
  per metric/company with no migration.

---

## Models & key fields

`ResourceRecommendation` (`models/resource_core.py`) — `task`, `required_skill`, `recommended_resource`, `score` (6,4), `rationale` (JSON), `recommendation_type` (assign/reallocate/level/hire/outsource), `status` (suggested/accepted/dismissed), `generated_by` (heuristic/ml).

## Utils & critical functions (`optimisation_feature/utils.py` → `RecommendationUtils`)

- **`generate`** — builds candidates from the company's resources filtered by the required skill (free hrs = availability − hard demand; cost via `resolve_rate`), ranks them, and replaces prior `suggested` rows for the same task/skill. Gated by the `optimise` domain.
- **`accept`** — reuses `AllocationUtils.create` to materialise a **soft** assignment and marks the recommendation accepted.
- **`dismiss` / `fetch`** — lifecycle + list.

**Engines (`engine_core/optimization/`):** `recommend.py` — `recommend_resources(candidates, weights, strategy)` behind a **`RecommendationStrategy`** interface (`HeuristicStrategy` default = weighted blend availability .40 / skill .30 / cost .20 / location .10; `get_strategy()` registry is the **Phase-10 ML hook**). `leveling.py` — `level_resources(load_by_resource)` flags overloaded vs slack days.
