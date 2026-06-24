"""
Phase 10 · Chunk 2 — FeatureBuilder (auto data-collection) tests.

Proves the system collects features from already-materialised module facts (the
Phase-8 DashboardKPISnapshot bundle) with no manual entry: a seeded snapshot →
reconciled FeatureVector, graceful coverage flagging when inputs are missing,
idempotent rebuild, default feature-set seeding, and the async rebuild endpoint.
"""
from datetime import date
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    DashboardKPISnapshot, FeatureSet, FeatureVector,
)
from project_management.planning_and_forecasting.ai_feature.feature_builder import FeatureBuilder
from project_management.planning_and_forecasting.ai_feature.seeding import (
    sync_feature_sets, FEATURE_SCHEMAS, feature_set_code,
)
from project_management.planning_and_forecasting import tasks
from .base import PlanningAPITestBase


class FeatureSetSeedingTests(PlanningAPITestBase):

    def test_sync_creates_one_set_per_target(self):
        touched = sync_feature_sets()
        self.assertEqual(touched, len(FEATURE_SCHEMAS))
        self.assertEqual(FeatureSet.objects.count(), len(FEATURE_SCHEMAS))
        cd = FeatureSet.objects.get(code=feature_set_code('completion_date'))
        self.assertEqual(cd.target, 'completion_date')
        self.assertIn('spi', cd.feature_schema)

    def test_sync_is_idempotent(self):
        sync_feature_sets()
        sync_feature_sets()
        self.assertEqual(FeatureSet.objects.count(), len(FEATURE_SCHEMAS))


class FeatureBuilderTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.pt = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-AI1', project_type=self.pt, project_location=self.location_01,
            project_name='AI Tower')
        sync_feature_sets()
        self.fs = FeatureSet.objects.get(code=feature_set_code('completion_date'))

    def _snapshot(self, **schedule):
        return DashboardKPISnapshot.objects.create(
            scope_level='project', scope_ref='PROJ-AI1', company=self.company_01,
            as_of_date=date(2026, 6, 1), health='amber',
            kpis={'schedule': {'spi': '0.90', 'sv_days': -3, 'pct_complete_actual': '0.45',
                               'forecast_finish': '2026-09-10', 'velocity': '0.8', **schedule}})

    def test_build_reconciles_with_dashboard_facts(self):
        self._snapshot()
        vector = FeatureBuilder(self.fs).build('PROJ-AI1', as_of=date(2026, 6, 1))
        self.assertEqual(FeatureVector.objects.count(), 1)
        self.assertEqual(vector.features['spi'], '0.90')
        self.assertEqual(vector.features['sv_days'], -3)
        self.assertEqual(vector.features['forecast_finish'], '2026-09-10')
        cov = vector.features['_coverage']
        self.assertIn('spi', cov['present'])
        # planned_start/end absent (no ProjectSchedule) → flagged, not an error.
        self.assertIn('planned_start', cov['missing'])

    def test_missing_facts_degrade_gracefully(self):
        # No dashboard snapshot at all → low coverage, no exception.
        out = FeatureBuilder(self.fs).build('PROJ-AI1', as_of=date(2026, 6, 1), persist=False)
        self.assertEqual(out['coverage']['present'], [])
        self.assertEqual(out['coverage']['coverage_pct'], 0.0)
        self.assertEqual(out['features']['spi'], None)

    def test_rebuild_is_idempotent(self):
        self._snapshot()
        FeatureBuilder(self.fs).build('PROJ-AI1', as_of=date(2026, 6, 1))
        FeatureBuilder(self.fs).build('PROJ-AI1', as_of=date(2026, 6, 1))
        self.assertEqual(
            FeatureVector.objects.filter(feature_set=self.fs, scope_ref='PROJ-AI1').count(), 1)

    def test_build_features_task(self):
        self._snapshot()
        res = tasks.build_features_task.apply(
            args=[self.fs.code, 'PROJ-AI1', '2026-06-01']).get()
        self.assertEqual(res['feature_set'], self.fs.code)
        self.assertEqual(FeatureVector.objects.count(), 1)


class FeatureRebuildEndpointTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        sync_feature_sets()
        self.fs = FeatureSet.objects.get(code=feature_set_code('cashflow'))

    def test_rebuild_requires_scope_ref(self):
        url = reverse('project_management:pf-ai-feature-set-rebuild', args=[self.fs.pk])
        r = self.client.post(url, {}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rebuild_enqueues_async(self):
        url = reverse('project_management:pf-ai-feature-set-rebuild', args=[self.fs.pk])
        with patch.object(tasks.build_features_task, 'delay',
                          side_effect=lambda *a: tasks.build_features_task.apply(args=list(a))) as m:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.client.post(url, {'scope_ref': 'PROJ-AI1'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_202_ACCEPTED, r.data)
        m.assert_called_once()
