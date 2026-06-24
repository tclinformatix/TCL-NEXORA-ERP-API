"""
API tests for Phase 7 · Part 4 — Checklists (templates + execution + auto-defect).
"""
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import (
    Checklist, ChecklistItem, ChecklistRun, ChecklistResult, Defect,
)
from .base import PlanningAPITestBase


class ChecklistAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    def _make_checklist(self, kind='qc'):
        url = reverse('project_management:quality-checklist-create-checklist')
        return self.client.post(url, {'company_id': self.company_01.pk, 'name': 'Pre-pour QC',
                                      'checklist_kind': kind}, format='json').data

    def _add_item(self, checklist_id, text, mandatory=True, weight=1):
        url = reverse('project_management:quality-checklist-add-item', kwargs={'pk': checklist_id})
        return self.client.post(url, {'text': text, 'response_type': 'pass_fail',
                                      'mandatory': mandatory, 'weight': weight}, format='json').data

    def test_checklist_crud_and_items(self):
        cl = self._make_checklist()
        self.assertTrue(cl['id'])
        i1 = self._add_item(cl['id'], 'Rebar spacing')
        self.assertEqual(i1['text'], 'Rebar spacing')
        get = reverse('project_management:quality-checklist-get-checklist', kwargs={'pk': cl['id']})
        dr = self.client.get(get)
        self.assertEqual(len(dr.data['items']), 1)

    def test_run_pass_no_defect(self):
        cl = self._make_checklist()
        i1 = self._add_item(cl['id'], 'Rebar spacing')
        i2 = self._add_item(cl['id'], 'Formwork clean')
        run_url = reverse('project_management:quality-checklist-run', kwargs={'pk': cl['id']})
        r = self.client.post(run_url, {'results': [
            {'item': i1['id'], 'passed': True}, {'item': i2['id'], 'passed': True},
        ]}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data['result'], 'pass')
        self.assertEqual(r.data['scoring']['score'], '100.00')
        self.assertEqual(Defect.objects.count(), 0)

    def test_run_fail_spawns_defect(self):
        cl = self._make_checklist()
        i1 = self._add_item(cl['id'], 'Rebar spacing', mandatory=True)
        run_url = reverse('project_management:quality-checklist-run', kwargs={'pk': cl['id']})
        r = self.client.post(run_url, {'results': [{'item': i1['id'], 'passed': False}]}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(r.data['result'], 'fail')
        self.assertIn('spawned_defect', r.data)
        self.assertEqual(Defect.objects.count(), 1)
        self.assertEqual(Defect.objects.first().found_in, 'review')

    def test_run_conditional_no_defect(self):
        cl = self._make_checklist()
        i1 = self._add_item(cl['id'], 'Mandatory', mandatory=True)
        i2 = self._add_item(cl['id'], 'Optional', mandatory=False)
        run_url = reverse('project_management:quality-checklist-run', kwargs={'pk': cl['id']})
        r = self.client.post(run_url, {'results': [
            {'item': i1['id'], 'passed': True}, {'item': i2['id'], 'passed': False},
        ]}, format='json')
        self.assertEqual(r.data['result'], 'conditional')
        self.assertEqual(Defect.objects.count(), 0)

    def test_run_requires_results(self):
        cl = self._make_checklist()
        self._add_item(cl['id'], 'X')
        run_url = reverse('project_management:quality-checklist-run', kwargs={'pk': cl['id']})
        r = self.client.post(run_url, {'results': []}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

    def test_runs_listing(self):
        cl = self._make_checklist()
        i1 = self._add_item(cl['id'], 'X')
        run_url = reverse('project_management:quality-checklist-run', kwargs={'pk': cl['id']})
        self.client.post(run_url, {'results': [{'item': i1['id'], 'passed': True}]}, format='json')
        runs_url = reverse('project_management:quality-checklist-runs', kwargs={'pk': cl['id']})
        lr = self.client.get(runs_url)
        self.assertEqual(lr.status_code, status.HTTP_200_OK)
        self.assertEqual(lr.data['count'], 1)
        self.assertEqual(ChecklistResult.objects.count(), 1)
