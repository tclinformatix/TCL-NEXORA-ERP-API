"""
Phase 5 · Part 4 — Issue register, scope logs (assumptions/constraints/dependencies),
RCA (generic), lessons-learned, plus risk close + occur→issue and the Celery tasks.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    RiskMatrixConfig, Risk, Issue, Assumption, Constraint, PlanningDependency,
    RootCauseAnalysis, LessonLearned,
)
from project_management.planning_and_forecasting.tasks import (
    risk_review_reminder_task, risk_exposure_recompute_task,
)
from .base import PlanningAPITestBase

PROB_LEVELS = [{'level': i, 'value': v} for i, v in [(1, 0.1), (2, 0.3), (3, 0.5), (4, 0.7), (5, 0.9)]]
IMPACT_LEVELS = [{'level': i, 'value': v} for i, v in [(1, 10), (2, 20), (3, 40), (4, 70), (5, 100)]]


class RiskIssuesAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-IS', project_type=self.project_type,
            project_location=self.location_01, project_name='Port')
        self.config = RiskMatrixConfig.objects.create(
            company=self.company_01, name='Default', probability_levels=PROB_LEVELS,
            impact_levels=IMPACT_LEVELS, scoring='multiplicative', is_default=True,
            threshold_low=Decimal('0'), threshold_medium=Decimal('15'),
            threshold_high=Decimal('35'), threshold_critical=Decimal('60'))

    def _make_risk(self, prob=5, impact=5, status_='in_treatment', ref='RISK-O', **kw):
        return Risk.objects.create(
            company=self.company_01, risk_ref=ref, project=self.project, title='Big risk',
            probability_level=prob, impact_level=impact, status=status_,
            inherent_score=Decimal('90'), residual_score=Decimal('90'), priority='critical', **kw)

    # ---- occur → issue ----
    def test_risk_occurred_spawns_issue(self):
        risk = self._make_risk(ref='RISK-O1')
        url = reverse('project_management:risk-register-update-risk', args=[str(risk.id)])
        resp = self.client.patch(url, {'status': 'occurred'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        issues = Issue.objects.filter(source_risk=risk)
        self.assertEqual(issues.count(), 1)
        self.assertTrue(issues.first().issue_ref.startswith('ISSUE-'))
        # Idempotent — re-occurring doesn't duplicate.
        self.client.patch(url, {'status': 'occurred'}, format='json')
        self.assertEqual(Issue.objects.filter(source_risk=risk).count(), 1)

    # ---- risk close ----
    def test_close_requires_reason(self):
        risk = self._make_risk(ref='RISK-C1')
        url = reverse('project_management:risk-register-close', kwargs={'pk': str(risk.id)})
        self.assertEqual(self.client.post(url, {}, format='json').status_code, status.HTTP_400_BAD_REQUEST)
        ok = self.client.post(url, {'closure_reason': 'Mitigated and no longer relevant'}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        risk.refresh_from_db()
        self.assertEqual(risk.status, 'closed')
        self.assertIsNotNone(risk.closed_at)
        self.assertTrue(ok.data['prompt_lesson'])  # critical → prompt a lesson

    # ---- issue CRUD + RCA-required guard ----
    def test_issue_create_and_close_requires_rca_for_high(self):
        url = reverse('project_management:risk-issue-create-issue')
        resp = self.client.post(url, {
            'company': self.company_01.id, 'project': str(self.project.pk),
            'title': 'Crane failure', 'severity': 'high', 'priority': 'high'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        issue_id = resp.data['id']

        upd = reverse('project_management:risk-issue-update-issue', args=[issue_id])
        blocked = self.client.patch(upd, {'status': 'closed'}, format='json')
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('root-cause', blocked.data['error'].lower())

        # Attach an RCA, then closing succeeds.
        rca_url = reverse('project_management:risk-rca-create-rca')
        rca = self.client.post(rca_url, {
            'target_type': 'issue', 'target_id': issue_id, 'method': '5whys',
            'root_cause': 'Bearing wear', 'corrective_action': 'Replace bearing'}, format='json')
        self.assertEqual(rca.status_code, status.HTTP_201_CREATED, rca.data)
        ok = self.client.patch(upd, {'status': 'closed'}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)

    def test_rca_fetch_by_target(self):
        risk = self._make_risk(ref='RISK-R1')
        rca_url = reverse('project_management:risk-rca-create-rca')
        self.client.post(rca_url, {'target_type': 'risk', 'target_id': str(risk.id),
                                   'method': 'fishbone', 'root_cause': 'X'}, format='json')
        listed = self.client.get(reverse('project_management:risk-rca-fetch-rca'),
                                 {'target_type': 'risk', 'target_id': str(risk.id)})
        self.assertEqual(listed.status_code, status.HTTP_200_OK, listed.data)
        self.assertEqual(len(listed.data), 1)
        self.assertEqual(listed.data[0]['method'], 'fishbone')

    # ---- scope logs ----
    def test_assumption_constraint_dependency_crud(self):
        a = self.client.post(reverse('project_management:risk-assumption-create-item'), {
            'company': self.company_01.id, 'project': str(self.project.pk),
            'statement': 'Permits approved by Q2', 'validity': 'pending'}, format='json')
        self.assertEqual(a.status_code, status.HTTP_201_CREATED, a.data)

        c = self.client.post(reverse('project_management:risk-constraint-create-item'), {
            'company': self.company_01.id, 'project': str(self.project.pk),
            'constraint_type': 'regulatory', 'description': 'No night work'}, format='json')
        self.assertEqual(c.status_code, status.HTTP_201_CREATED, c.data)

        d = self.client.post(reverse('project_management:risk-dependency-create-item'), {
            'company': self.company_01.id, 'project': str(self.project.pk),
            'dependency_type': 'vendor', 'description': 'Steel delivery', 'status': 'at_risk'}, format='json')
        self.assertEqual(d.status_code, status.HTTP_201_CREATED, d.data)

        self.assertEqual(Assumption.objects.count(), 1)
        self.assertEqual(Constraint.objects.count(), 1)
        self.assertEqual(PlanningDependency.objects.count(), 1)

        listed = self.client.get(reverse('project_management:risk-dependency-fetch-items'),
                                 {'company_id': self.company_01.id,
                                  'project': self.project.project_code, 'status': 'at_risk'})
        self.assertEqual(listed.status_code, status.HTTP_200_OK)
        self.assertEqual(len(listed.data['results']), 1)

    # ---- lessons learned + search ----
    def test_lessons_search(self):
        url = reverse('project_management:risk-lesson-create-lesson')
        self.client.post(url, {'company': self.company_01.id, 'project': self.project.project_code,
                               'title': 'Procure steel early',
                               'source_type': 'risk', 'recommendation': 'Order long-lead items first',
                               'tags': ['procurement', 'schedule']}, format='json')
        self.client.post(url, {'company': self.company_01.id, 'project': self.project.project_code,
                               'title': 'Daily safety briefing',
                               'source_type': 'issue'}, format='json')
        search = reverse('project_management:risk-lesson-search')
        # the register is scoped per project, like every other risk read
        resp = self.client.get(search, {'company_id': self.company_01.id,
                                        'project': self.project.project_code, 'q': 'steel'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(len(resp.data['results']), 1)
        self.assertEqual(resp.data['results'][0]['title'], 'Procure steel early')

    # ---- celery tasks ----
    def test_review_reminder_task_counts_due(self):
        self._make_risk(ref='RISK-DUE', owner=self.employee_01,
                        next_review_date=date(2026, 1, 1))  # past → due
        self._make_risk(ref='RISK-FUT', owner=self.employee_01,
                        next_review_date=date(2099, 1, 1))  # future → not due
        result = risk_review_reminder_task.apply(kwargs={'as_of': '2026-06-21'}).get()
        self.assertEqual(result['risks_due'], 1)

    def test_exposure_recompute_task(self):
        self._make_risk(ref='RISK-EX', cost_impact_amount=Decimal('1000'))
        result = risk_exposure_recompute_task.apply().get()
        self.assertGreaterEqual(result['companies'], 1)
