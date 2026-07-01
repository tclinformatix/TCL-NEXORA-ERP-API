"""
Phase 10 · Chunk 2 — FeatureBuilder (auto data collection).

**The system collects features from the modules; the user never enters them.** The
FeatureBuilder reads facts that Phases 1-9 have *already materialised* — primarily
the Phase-8 ``DashboardKPISnapshot`` bundle (which itself aggregates schedule/cost/
cash/resource/risk/quality facts), supplemented by a few direct fact reads
(schedule span, burn velocity) — and writes a point-in-time ``FeatureVector``.

It is **declarative**: each ``FeatureSet.feature_schema`` maps a feature name to a
``source`` path (e.g. ``dashboard.schedule.spi``) resolved against a fact context
assembled once per scope. Missing inputs are **not** errors — they are recorded in
``features['_coverage']`` so a strategy can lower its confidence and flag them in the
explanation (SDD §6.6). No request, no I/O beyond reads — safe under Celery.
"""

import logging

from django.utils import timezone

from ..models import (
    FeatureVector, DashboardKPISnapshot, ProjectSchedule, BurnSeries,
    Portfolio, Program,
)

logger = logging.getLogger(__name__)


def _walk(context, path):
    """Resolve a dotted ``source`` path against the fact context; None if absent."""
    node = context
    for part in path.split('.'):
        if isinstance(node, dict):
            node = node.get(part)
        else:
            return None
        if node is None:
            return None
    return node


class FeatureBuilder:
    """
    Assemble a ``FeatureVector`` for one ``FeatureSet`` + scope, from already-
    materialised module facts. Construct request-free; call :meth:`build`.
    """

    def __init__(self, feature_set):
        self.feature_set = feature_set

    # ---------------- scope resolution ----------------
    def _resolve_project(self, scope_ref):
        from project_management.models import Project
        return (Project.objects.select_related('project_type__company')
                .filter(project_code=scope_ref).first())

    def _primary_schedule(self, project):
        schedules = list(project.schedules.all())
        if not schedules:
            return None
        active = next((s for s in schedules if s.status == 'active'), None)
        return active or sorted(schedules, key=lambda s: (s.version or 0), reverse=True)[0]

    # ---------------- fact context (auto-collected) ----------------
    def _dashboard_bundle(self, scope_level, scope_ref, as_of):
        """Latest DashboardKPISnapshot bundle for the scope; assemble it if absent."""
        snap = (DashboardKPISnapshot.objects
                .filter(scope_level=scope_level, scope_ref=scope_ref)
                .order_by('-as_of_date', '-computed_at').first())
        if snap:
            return snap.kpis or {}, str(snap.id)
        # No snapshot yet — assemble one request-free (system context).
        try:
            from ..dashboard_feature.utils import DashboardUtils
            utils = DashboardUtils(None)
            if scope_level == 'project':
                project = self._resolve_project(scope_ref)
                if project:
                    snap = utils.assemble_project(project, as_of=as_of, source='ai_feature')
            elif scope_level == 'program':
                program = Program.objects.filter(pk=scope_ref).first()
                if program:
                    snap = utils.assemble_program(program, as_of=as_of, source='ai_feature')
            elif scope_level == 'portfolio':
                portfolio = Portfolio.objects.filter(pk=scope_ref).first()
                if portfolio:
                    snap = utils.assemble_portfolio(portfolio, as_of=as_of, source='ai_feature')
        except Exception as e:  # pragma: no cover - defensive: degrade, never raise
            logger.warning(f"FeatureBuilder could not assemble dashboard for "
                           f"{scope_level}:{scope_ref}: {e}")
            return {}, None
        return (snap.kpis or {}, str(snap.id)) if snap else ({}, None)

    def _schedule_meta(self, scope_level, scope_ref):
        """Schedule span + a burn-velocity reading (project scope only)."""
        meta = {'schedule_meta': {}, 'burn': {}}
        if scope_level != 'project':
            return meta
        project = self._resolve_project(scope_ref)
        if not project:
            return meta
        schedule = self._primary_schedule(project)
        if not schedule:
            return meta
        meta['schedule_meta'] = {
            'planned_start': schedule.planning_start_date.isoformat() if schedule.planning_start_date else None,
            'planned_end': schedule.planning_end_date.isoformat() if schedule.planning_end_date else None,
        }
        burn = (BurnSeries.objects.filter(schedule=schedule)
                .order_by('-as_of_date').first())
        if burn:
            meta['burn'] = {'velocity': None if burn.velocity is None else str(burn.velocity)}
        return meta

    def _build_context(self, scope_level, scope_ref, as_of):
        bundle, dashboard_snapshot_id = self._dashboard_bundle(scope_level, scope_ref, as_of)
        context = {'dashboard': bundle}
        context.update(self._schedule_meta(scope_level, scope_ref))
        return context, dashboard_snapshot_id

    # ---------------- build ----------------
    def build(self, scope_ref, as_of=None, persist=True):
        """
        Collect features for one scope into a ``FeatureVector`` (idempotent upsert on
        ``(feature_set, scope_ref, as_of_date)``). Returns the saved vector (or, when
        ``persist=False``, a dict ``{features, coverage}`` for unit inspection).
        """
        as_of = as_of or timezone.localdate()
        scope_level = self.feature_set.scope_level
        schema = self.feature_set.feature_schema or {}

        context, dashboard_snapshot_id = self._build_context(scope_level, scope_ref, as_of)

        features = {}
        present, missing = [], []
        for name, spec in schema.items():
            source = (spec or {}).get('source') if isinstance(spec, dict) else spec
            value = _walk(context, source) if source else None
            features[name] = value
            (present if value is not None else missing).append(name)

        declared = len(schema) or 1
        coverage = {
            'present': present,
            'missing': missing,
            'coverage_pct': round(len(present) / declared * 100, 2),
            'dashboard_snapshot_id': dashboard_snapshot_id,
            'as_of': as_of.isoformat(),
        }
        features['_coverage'] = coverage

        if not persist:
            return {'features': features, 'coverage': coverage}

        vector, _created = FeatureVector.objects.update_or_create(
            feature_set=self.feature_set, scope_ref=scope_ref, as_of_date=as_of,
            defaults={'features': features})
        return vector
