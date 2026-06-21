"""
Phase 5 · Part 2 — Risk responses, escalation, and the signatory-backed
acceptance + response sign-off (submit + system-triggered post-resolution hooks).
"""
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    RiskMatrixConfig, Risk, RiskResponse, RiskEscalation,
)
from project_management.planning_and_forecasting.risk_feature.utils import RiskUtils, RiskResponseUtils
from project_management.planning_and_forecasting.engine_core.risk_scoring.scoring import (
    score_risk, residual_score, bucket_priority,
)
from .base import PlanningAPITestBase

PROB_LEVELS = [{'level': i, 'value': v} for i, v in [(1, 0.1), (2, 0.3), (3, 0.5), (4, 0.7), (5, 0.9)]]
IMPACT_LEVELS = [{'level': i, 'value': v} for i, v in [(1, 10), (2, 20), (3, 40), (4, 70), (5, 100)]]


class RiskApprovalAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-RA', project_type=self.project_type,
            project_location=self.location_01, project_name='Tunnel')
        RiskMatrixConfig.objects.create(
            company=self.company_01, name='Default', probability_levels=PROB_LEVELS,
            impact_levels=IMPACT_LEVELS, scoring='multiplicative', is_default=True,
            threshold_low=Decimal('0'), threshold_medium=Decimal('15'),
            threshold_high=Decimal('35'), threshold_critical=Decimal('60'))

    def _make_risk(self, prob=4, impact=4, **kw):
        config = RiskMatrixConfig.objects.get(company=self.company_01)
        inherent = score_risk(prob, impact, config)
        residual = residual_score(None, None, config, fallback_probability_level=prob, fallback_impact_level=impact)
        worst = inherent if inherent >= residual else residual
        return Risk.objects.create(
            company=self.company_01, risk_ref=f"RISK-{prob}{impact}", project=self.project,
            title='Risk', probability_level=prob, impact_level=impact, status='assessed',
            inherent_score=inherent, residual_score=residual, priority=bucket_priority(worst, config), **kw)

    # ---- responses ----
    def test_create_and_fetch_response(self):
        risk = self._make_risk()
        url = reverse('project_management:risk-response-create-response')
        resp = self.client.post(url, {
            'risk': str(risk.id), 'response_kind': 'mitigation',
            'action_description': 'Build a cofferdam', 'cost_estimate': '50000'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['approval_status'], 'not_submitted')

        list_url = reverse('project_management:risk-response-fetch-responses')
        listed = self.client.get(list_url, {'risk': str(risk.id)})
        self.assertEqual(len(listed.data), 1)

    def test_submit_response_without_engine_returns_400(self):
        risk = self._make_risk()
        response = RiskResponse.objects.create(risk=risk, response_kind='mitigation', action_description='x')
        url = reverse('project_management:risk-response-submit', kwargs={'pk': str(response.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', resp.data['error'].lower())

    def test_post_response_approval_and_rejection_hooks(self):
        risk = self._make_risk()
        response = RiskResponse.objects.create(risk=risk, response_kind='mitigation',
                                               action_description='x', approval_status='submitted')
        RiskResponseUtils.post_response_approval(response.id)
        response.refresh_from_db()
        self.assertEqual(response.approval_status, 'approved')
        self.assertIsNotNone(response.approved_at)

        RiskResponseUtils.post_response_rejection(response.id)
        response.refresh_from_db()
        self.assertEqual(response.approval_status, 'rejected')

    # ---- high/critical needs-a-response guard ----
    def test_high_risk_blocks_treatment_without_response(self):
        risk = self._make_risk(prob=4, impact=4)  # 0.7×70=49 → high
        self.assertEqual(risk.priority, 'high')
        url = reverse('project_management:risk-register-update-risk', args=[str(risk.id)])
        resp = self.client.patch(url, {'status': 'in_treatment'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('response', resp.data['error'].lower())

        RiskResponse.objects.create(risk=risk, response_kind='mitigation', action_description='plan')
        ok = self.client.patch(url, {'status': 'in_treatment'}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ok.data['status'], 'in_treatment')

    # ---- acceptance ----
    def test_submit_acceptance_requires_strategy_and_justification(self):
        risk = self._make_risk()
        url = reverse('project_management:risk-register-submit-acceptance', kwargs={'pk': str(risk.id)})
        # wrong strategy
        self.assertEqual(self.client.post(url, {}, format='json').status_code, status.HTTP_400_BAD_REQUEST)
        # right strategy, no justification
        risk.response_strategy = 'accept'
        risk.save(update_fields=['response_strategy'])
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('justification', resp.data['error'].lower())

    def test_submit_acceptance_without_engine_returns_400(self):
        risk = self._make_risk(response_strategy='accept', acceptance_justification='Cost of mitigation exceeds impact')
        url = reverse('project_management:risk-register-submit-acceptance', kwargs={'pk': str(risk.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', resp.data['error'].lower())

    def test_post_acceptance_approval_and_rejection_hooks(self):
        risk = self._make_risk(response_strategy='accept', acceptance_justification='ok')
        RiskUtils.post_risk_acceptance_approval(risk.id)
        risk.refresh_from_db()
        self.assertEqual(risk.status, 'accepted')

        RiskUtils.post_risk_acceptance_rejection(risk.id)
        risk.refresh_from_db()
        self.assertEqual(risk.status, 'assessed')  # no responses → back to assessed

    # ---- escalation ----
    def test_escalate_records_trail(self):
        risk = self._make_risk()
        url = reverse('project_management:risk-register-escalate', kwargs={'pk': str(risk.id)})
        resp = self.client.post(url, {
            'escalated_to': str(self.employee_01.pk), 'reason': 'Breached review date'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertEqual(resp.data['level_before'], risk.priority)
        self.assertTrue(RiskEscalation.objects.filter(risk=risk).exists())

        list_url = reverse('project_management:risk-register-escalations', kwargs={'pk': str(risk.id)})
        listed = self.client.get(list_url)
        self.assertEqual(len(listed.data), 1)

    def test_escalate_requires_target(self):
        risk = self._make_risk()
        url = reverse('project_management:risk-register-escalate', kwargs={'pk': str(risk.id)})
        resp = self.client.post(url, {'reason': 'x'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
