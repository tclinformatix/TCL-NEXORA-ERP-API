"""
Phase 3 · Part 2 — Budget version approval workflow: submit (signatory),
freeze (baseline), and the system-triggered post-approval/rejection hooks.
"""
from decimal import Decimal

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ProjectBudget, BudgetVersion, BudgetLine,
)
from project_management.planning_and_forecasting.budget_feature.utils import BudgetVersionUtils
from .base import PlanningAPITestBase


class BudgetApprovalAPITestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-C', project_type=self.project_type,
            project_location=self.location_01, project_name='Dam')

    # ---- helpers ----
    def _make_budget(self):
        budget = ProjectBudget.objects.create(
            project=self.project, company=self.company_01, title='FY26', code='BUD-0001')
        version = BudgetVersion.objects.create(budget=budget, version_no=1, status='draft', is_current=True)
        return budget, version

    def _add_line(self, version, base=Decimal('1000.000'), cost_type='labor'):
        return BudgetLine.objects.create(
            version=version, cost_type=cost_type, cost_nature='opex', description='L',
            quantity=Decimal('1'), unit_rate=base, planned_amount=base, planned_amount_base=base)

    # ---- submit ----
    def test_submit_requires_lines(self):
        _, version = self._make_budget()
        url = reverse('project_management:budget-planning-version-submit', kwargs={'pk': str(version.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('line', resp.data['error'].lower())

    def test_submit_without_engine_returns_400(self):
        _, version = self._make_budget()
        self._add_line(version)
        url = reverse('project_management:budget-planning-version-submit', kwargs={'pk': str(version.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', resp.data['error'].lower())

    # ---- post-resolution hooks (system-triggered) ----
    def test_post_budget_approval_sets_approved(self):
        _, version = self._make_budget()
        version.status = 'submitted'
        version.save(update_fields=['status'])
        BudgetVersionUtils.post_budget_approval(version.id)
        version.refresh_from_db()
        self.assertEqual(version.status, 'approved')
        self.assertIsNotNone(version.approved_at)

    def test_post_budget_rejection_opens_new_draft_revision(self):
        budget, version = self._make_budget()
        self._add_line(version, base=Decimal('700.000'))
        self._add_line(version, base=Decimal('300.000'), cost_type='equipment')
        version.status = 'submitted'
        version.save(update_fields=['status'])

        BudgetVersionUtils.post_budget_rejection(version.id)
        version.refresh_from_db()
        self.assertEqual(version.status, 'rejected')
        self.assertFalse(version.is_current)

        revision = BudgetVersion.objects.filter(budget=budget, status='draft').order_by('-version_no').first()
        self.assertIsNotNone(revision)
        self.assertEqual(revision.version_no, 2)
        self.assertEqual(revision.version_type, 'revised')
        self.assertTrue(revision.is_current)
        self.assertEqual(revision.parent_version_id, version.id)
        self.assertEqual(BudgetLine.objects.filter(version=revision).count(), 2)
        self.assertEqual(revision.total_planned_cost, Decimal('1000.000'))

    # ---- freeze (baseline) ----
    def test_freeze_requires_approved(self):
        _, version = self._make_budget()
        url = reverse('project_management:budget-planning-version-freeze', kwargs={'pk': str(version.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_freeze_sets_baseline_and_activates_budget(self):
        budget, version = self._make_budget()
        version.status = 'approved'
        version.save(update_fields=['status'])
        url = reverse('project_management:budget-planning-version-freeze', kwargs={'pk': str(version.id)})
        resp = self.client.post(url, {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['status'], 'frozen')
        self.assertTrue(resp.data['is_baseline'])
        budget.refresh_from_db()
        self.assertEqual(budget.status, 'active')

        # A second approved version frozen as baseline displaces the first.
        v2 = BudgetVersion.objects.create(budget=budget, version_no=2, status='approved', is_current=True)
        url2 = reverse('project_management:budget-planning-version-freeze', kwargs={'pk': str(v2.id)})
        self.assertEqual(self.client.post(url2, {}, format='json').status_code, status.HTTP_200_OK)
        version.refresh_from_db()
        self.assertFalse(version.is_baseline)
        self.assertTrue(BudgetVersion.objects.get(pk=v2.id).is_baseline)
