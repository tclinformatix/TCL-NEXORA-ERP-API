"""
Phase 10 · Chunk 5 — insights, early-warning rules, executive summary tests.

Pure rule evaluation; rule-driven Insight(early_warning) creation with HRM
notification and per-scope/target/day dedup; insight lifecycle; and the composed
executive summary.
"""
from datetime import date
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import (
    Prediction, Insight, AIAlertRule, Notification,
)
from project_management.planning_and_forecasting.ai_feature.rules import evaluate_condition
from project_management.planning_and_forecasting.ai_feature.insight_utils import InsightUtils
from .base import PlanningAPITestBase


class RuleEvaluationTests(SimpleTestCase):

    def test_single_comparison(self):
        self.assertTrue(evaluate_condition({'metric': 'probability', 'op': '>', 'value': 0.5},
                                           {'probability': 0.8}))
        self.assertFalse(evaluate_condition({'metric': 'probability', 'op': '>', 'value': 0.5},
                                            {'probability': 0.3}))

    def test_all_any(self):
        cond_all = {'all': [{'metric': 'p', 'op': '>', 'value': 0.5},
                            {'metric': 'q', 'op': '<', 'value': 10}]}
        self.assertTrue(evaluate_condition(cond_all, {'p': 0.9, 'q': 3}))
        self.assertFalse(evaluate_condition(cond_all, {'p': 0.9, 'q': 30}))
        cond_any = {'any': [{'metric': 'p', 'op': '>', 'value': 0.9},
                            {'metric': 'q', 'op': '<', 'value': 5}]}
        self.assertTrue(evaluate_condition(cond_any, {'p': 0.1, 'q': 1}))

    def test_bad_condition_is_false(self):
        self.assertFalse(evaluate_condition({}, {'x': 1}))
        self.assertFalse(evaluate_condition({'metric': 'x', 'op': '??', 'value': 1}, {'x': 1}))
        self.assertFalse(evaluate_condition({'metric': 'missing', 'op': '>', 'value': 1}, {'x': 1}))


class EarlyWarningTests(PlanningAPITestBase):

    def _prediction(self, target='overrun_prob', pv=None):
        return Prediction.objects.create(
            target=target, scope_level='project', scope_ref='PROJ-W', company=self.company_01,
            predicted_value=pv or {'probability': 0.8}, confidence='0.7',
            explanation={'narrative': 'Overrun likely.', 'drivers': [{'factor': 'cpi'}]},
            as_of_date=date(2026, 6, 1), status='active')

    def _rule(self, **kw):
        defaults = dict(company=self.company_01, target='overrun_prob', severity='high',
                        condition={'metric': 'probability', 'op': '>', 'value': 0.6},
                        recipients=['EMP-001'], channel='hrm', is_active=True)
        defaults.update(kw)
        return AIAlertRule.objects.create(**defaults)

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_rule_fires_insight_and_notifies(self, _hrm):
        self._rule()
        pred = self._prediction()
        created = InsightUtils(None).evaluate_rules(pred)
        self.assertEqual(len(created), 1)
        insight = created[0]
        self.assertEqual(insight.insight_type, 'early_warning')
        self.assertEqual(insight.severity, 'high')
        self.assertEqual(insight.category, 'cost')
        self.assertEqual(insight.linked_prediction_id, pred.id)
        # Notification ledger row written for the recipient.
        self.assertTrue(Notification.objects.filter(category='system').exists())

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_dedup_per_scope_target_day(self, _hrm):
        self._rule()
        first = InsightUtils(None).evaluate_rules(self._prediction())
        second = InsightUtils(None).evaluate_rules(self._prediction())  # same scope/target/day
        self.assertEqual(len(first), 1)
        self.assertEqual(len(second), 0)
        self.assertEqual(Insight.objects.filter(insight_type='early_warning').count(), 1)

    @patch('sync_consumer.utils.HRMServiceClient')
    def test_rule_not_met_no_insight(self, _hrm):
        self._rule()
        pred = self._prediction(pv={'probability': 0.2})
        self.assertEqual(len(InsightUtils(None).evaluate_rules(pred)), 0)


class InsightApiTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.pred = Prediction.objects.create(
            target='completion_date', scope_level='project', scope_ref='PROJ-S', company=self.company_01,
            predicted_value={'date': '2026-09-01'}, confidence='0.6',
            explanation={'narrative': 'Completion 2026-09-01.'}, as_of_date=date(2026, 6, 1), status='active')
        self.insight = Insight.objects.create(
            scope_level='project', scope_ref='PROJ-S', company=self.company_01,
            insight_type='early_warning', category='schedule', severity='high',
            title='Early warning: Completion', narrative='Slipping.', linked_prediction=self.pred,
            status='new')

    def test_list_and_lifecycle(self):
        list_url = reverse('project_management:pf-ai-insight-insights')
        r = self.client.get(list_url, {'scope': 'PROJ-S', 'status': 'new'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(r.data['count'], 1)

        ack_url = reverse('project_management:pf-ai-insight-acknowledge', args=[self.insight.id])
        r = self.client.post(ack_url, {}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, 'acknowledged')
        self.assertIsNotNone(self.insight.handled_at)

    def test_dismiss(self):
        url = reverse('project_management:pf-ai-insight-dismiss', args=[self.insight.id])
        r = self.client.post(url, {}, format='json')
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.insight.refresh_from_db()
        self.assertEqual(self.insight.status, 'dismissed')

    def test_executive_summary(self):
        url = reverse('project_management:pf-ai-insight-executive-summary')
        r = self.client.get(url, {'scope_level': 'project', 'scope': 'PROJ-S'})
        self.assertEqual(r.status_code, status.HTTP_200_OK, r.data)
        self.assertEqual(len(r.data['predictions']), 1)
        self.assertIn('Executive summary', r.data['summary'])
        self.assertEqual(len(r.data['open_insights']), 1)

    def test_executive_summary_requires_scope(self):
        url = reverse('project_management:pf-ai-insight-executive-summary')
        r = self.client.get(url, {'scope_level': 'project'})
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
