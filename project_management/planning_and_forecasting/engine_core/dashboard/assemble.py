"""
Pure KPI-bundle assembly for the dashboard (Phase 8).

ORM-free, side-effect-free. The service reads each engine's materialised facts /
query services, hands the already-computed numbers here, and gets back the single
canonical bundle shape that dashboards and reports share (SDD §3/§12). Keeping the
*shape* in one pure function guarantees every scope/snapshot/report speaks the same
KPI vocabulary; the *numbers* still originate in the owning engine.
"""

# Canonical KPI keys per domain section (SDD §3). Missing values default to None so
# the bundle shape is stable regardless of which engines have data.
SECTION_KEYS = {
    'schedule': [
        'spi', 'sv_days', 'pct_complete_planned', 'pct_complete_actual',
        'milestones_due', 'milestones_hit', 'milestones_missed', 'slip_days',
        'critical_path_len', 'forecast_finish', 'velocity',
    ],
    'cost': [
        'cpi', 'cv', 'bac', 'eac', 'etc', 'vac', 'budget_vs_actual_pct',
        'burn_rate', 'contingency_used_pct', 'forecast_cost',
    ],
    'cash': [
        'planned_inflow', 'planned_outflow', 'net', 'cumulative', 'cash_runway',
    ],
    'resource': [
        'avg_utilisation', 'overallocation_count', 'bench_pct', 'capacity_vs_demand',
        'team_load', 'department_load', 'skill_coverage',
    ],
    'risk': [
        'open_risk_exposure', 'top_risks', 'high_critical_count', 'risk_trend',
        'open_issues', 'overdue_responses',
    ],
    'quality': [
        'open_defects', 'critical_defects', 'ncr_open', 'ncr_closure_rate',
        'capa_closure_rate', 'first_pass_yield', 'rework_pct',
    ],
    'portfolio': [
        'composite_health', 'on_time_pct', 'on_budget_pct', 'strategic_alignment_pct',
        'project_count_by_health',
    ],
}


def _normalise_section(section, provided):
    """Return a dict with all canonical keys for ``section``, filled from ``provided``."""
    provided = provided or {}
    return {key: provided.get(key) for key in SECTION_KEYS[section]}


def build_kpi_bundle(parts):
    """
    Assemble the canonical KPI bundle from a ``{section: {metric: value}}`` mapping.

    Every section/key is present (None when absent) so the bundle is uniform across
    scopes. Unknown sections in ``parts`` are ignored; unknown keys within a known
    section are dropped (the bundle is the contract).
    """
    parts = parts or {}
    return {section: _normalise_section(section, parts.get(section)) for section in SECTION_KEYS}
