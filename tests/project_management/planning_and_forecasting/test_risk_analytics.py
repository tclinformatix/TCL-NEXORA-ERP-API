"""
Phase 5 · Part 3 — Risk analytics (matrix/heatmap/exposure) and the Phase-4
DelayEvent schedule-impact injection.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    RiskMatrixConfig, Risk, ProjectSchedule, DelayEvent,
)
from project_management.planning_and_forecasting.engine_core.risk_scoring import analytics
from project_management.planning_and_forecasting.engine_core.risk_scoring.impact import (
    should_inject, build_delay_event_data,
)
from project_management.planning_and_forecasting.engine_core.risk_scoring.scoring import (
    score_risk, residual_score, bucket_priority,
)
from .base import PlanningAPITestBase

PROB_LEVELS = [{'level': i, 'label': f'P{i}', 'value': v} for i, v in [(1, 0.1), (2, 0.3), (3, 0.5), (4, 0.7), (5, 0.9)]]
IMPACT_LEVELS = [{'level': i, 'label': f'I{i}', 'value': v} for i, v in [(1, 10), (2, 20), (3, 40), (4, 70), (5, 100)]]

CONFIG = {
    'probability_levels': PROB_LEVELS, 'impact_levels': IMPACT_LEVELS, 'scoring': 'multiplicative',
    'threshold_low': Decimal('0'), 'threshold_medium': Decimal('15'),
    'threshold_high': Decimal('35'), 'threshold_critical': Decimal('60'),
}


def _risk(pl, il, residual, cost, priority='high', risk_type='threat', ref='R1', when=date(2026, 1, 5)):
    return {
        'id': ref, 'risk_ref': ref, 'title': ref, 'probability_level': pl, 'impact_level': il,
        'residual_score': Decimal(str(residual)), 'cost_impact_amount': Decimal(str(cost)),
        'priority': priority, 'risk_type': risk_type, 'identified_date': when,
    }


class RiskAnalyticsEngineTestCase(SimpleTestCase):

    def test_build_matrix_counts_cells(self):
        risks = [_risk(4, 4, 49, 1000, ref='A'), _risk(4, 4, 49, 1000, ref='B'), _risk(1, 1, 1, 0, ref='C')]
        out = analytics.build_matrix(risks, CONFIG)
        self.assertEqual(out['total'], 3)
        cell_44 = next(c for c in out['cells'] if c['probability_level'] == 4 and c['impact_level'] == 4)
        self.assertEqual(cell_44['count'], 2)
        self.assertEqual(cell_44['priority'], 'high')  # 0.7×70=49
        self.assertEqual(sorted(cell_44['risk_ids']), ['A', 'B'])

    def test_heatmap_exposure(self):
        risks = [_risk(4, 4, 49, 1000, ref='A'), _risk(5, 5, 90, 2000, priority='critical', ref='B')]
        out = analytics.build_heatmap(risks, CONFIG)
        # exposure = Σ residual×cost = 49*1000 + 90*2000 = 49000 + 180000 = 229000
        self.assertEqual(Decimal(out['total_exposure']), Decimal('229000.000'))
        self.assertEqual(out['priority_breakdown'], {'high': 1, 'critical': 1})

    def test_total_exposure_and_top_risks(self):
        risks = [_risk(4, 4, 49, 1000, ref='A'), _risk(5, 5, 90, 2000, priority='critical', ref='B')]
        exp = analytics.total_exposure(risks)
        self.assertEqual(Decimal(exp['score_exposure']), Decimal('229000.000'))
        self.assertEqual(Decimal(exp['cost_impact_total']), Decimal('3000.000'))
        top = analytics.top_risks(risks, 1)
        self.assertEqual(top[0]['risk_ref'], 'B')  # highest exposure first

    def test_risk_trend_by_month(self):
        risks = [_risk(4, 4, 49, 1000, ref='A', when=date(2026, 1, 5)),
                 _risk(4, 4, 49, 1000, ref='B', when=date(2026, 2, 9))]
        trend = analytics.risk_trend(risks)
        self.assertEqual([t['period'] for t in trend], ['2026-01', '2026-02'])

    def test_should_inject_and_builder(self):
        self.assertTrue(should_inject('in_treatment', 5))
        self.assertFalse(should_inject('assessed', 5))
        self.assertFalse(should_inject('occurred', 0))
        data = build_delay_event_data('occurred', 7, date(2026, 1, 1), 'RISK-0001')
        self.assertEqual(data['delay_type'], 'risk')
        self.assertEqual(data['status'], 'active')
        self.assertEqual(data['source_reference'], 'RISK-0001')
        self.assertEqual(data['expected_days'], 7)


class RiskAnalyticsAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-AN', project_type=self.project_type,
            project_location=self.location_01, project_name='Metro')
        self.config = RiskMatrixConfig.objects.create(
            company=self.company_01, name='Default', probability_levels=PROB_LEVELS,
            impact_levels=IMPACT_LEVELS, scoring='multiplicative', is_default=True,
            threshold_low=Decimal('0'), threshold_medium=Decimal('15'),
            threshold_high=Decimal('35'), threshold_critical=Decimal('60'))

    def _make_risk(self, prob=4, impact=4, cost='1000', status_='assessed', schedule_impact_days=0, ref='RISK-A'):
        inherent = score_risk(prob, impact, self.config)
        residual = residual_score(None, None, self.config, fallback_probability_level=prob, fallback_impact_level=impact)
        worst = inherent if inherent >= residual else residual
        return Risk.objects.create(
            company=self.company_01, risk_ref=ref, project=self.project, title='R',
            probability_level=prob, impact_level=impact, status=status_,
            schedule_impact_days=schedule_impact_days, cost_impact_amount=Decimal(cost),
            identified_date=date(2026, 1, 10),
            inherent_score=inherent, residual_score=residual, priority=bucket_priority(worst, self.config))

    def test_matrix_endpoint(self):
        self._make_risk(ref='RISK-A')
        self._make_risk(prob=1, impact=1, cost='0', ref='RISK-B')
        url = reverse('project_management:risk-analytics-matrix')
        resp = self.client.get(url, {'company_id': self.company_01.id, 'project': self.project.project_code})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['total'], 2)
        self.assertEqual(len(resp.data['cells']), 25)  # full 5×5 grid

    def test_exposure_endpoint(self):
        self._make_risk(cost='1000', ref='RISK-A')
        url = reverse('project_management:risk-analytics-exposure')
        resp = self.client.get(url, {'company_id': self.company_01.id, 'project': self.project.project_code})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertIn('score_exposure', resp.data)
        self.assertIn('top_risks', resp.data)
        self.assertIn('trend', resp.data)

    def test_matrix_requires_company(self):
        url = reverse('project_management:risk-analytics-matrix')
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    # ---- schedule impact injection ----
    def _schedule(self):
        return ProjectSchedule.objects.create(
            project=self.project, title='Sched', planning_start_date=date(2026, 1, 1),
            planning_end_date=date(2026, 12, 31), created_by=self.employee_01)

    def test_sync_schedule_impact_injects_delay(self):
        schedule = self._schedule()
        risk = self._make_risk(status_='in_treatment', schedule_impact_days=5, ref='RISK-D')
        # high risk needs a response before entering treatment, but it is created directly here.
        url = reverse('project_management:risk-register-sync-schedule-impact', kwargs={'pk': str(risk.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(resp.data['created'])
        delay = DelayEvent.objects.get(schedule=schedule, source_reference='RISK-D', delay_type='risk')
        self.assertEqual(delay.expected_days, 5)
        self.assertEqual(delay.status, 'projected')

        # Re-sync is idempotent (updates the same row).
        resp2 = self.client.post(url, {}, format='json')
        self.assertFalse(resp2.data['created'])
        self.assertEqual(DelayEvent.objects.filter(source_reference='RISK-D').count(), 1)

    def test_sync_resolves_when_no_longer_impacting(self):
        self._schedule()
        risk = self._make_risk(status_='in_treatment', schedule_impact_days=5, ref='RISK-E')
        url = reverse('project_management:risk-register-sync-schedule-impact', kwargs={'pk': str(risk.id)})
        self.client.post(url, {}, format='json')
        # Risk no longer in treatment → prior delay resolved.
        risk.status = 'mitigated'
        risk.save(update_fields=['status'])
        self.client.post(url, {}, format='json')
        self.assertEqual(DelayEvent.objects.get(source_reference='RISK-E').status, 'resolved')

    def test_sync_without_schedule_returns_400(self):
        risk = self._make_risk(status_='occurred', schedule_impact_days=3, ref='RISK-F')
        url = reverse('project_management:risk-register-sync-schedule-impact', kwargs={'pk': str(risk.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('schedule', resp.data['error'].lower())
