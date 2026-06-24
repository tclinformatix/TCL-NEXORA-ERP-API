"""
API tests for Phase 7 · Part 3 — Inspection & Test planning + execution, the
inventory QCInspection link, and auto-defect on a failed inspection.
"""
from unittest.mock import patch

from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ScopeBaseline, Deliverable, InspectionPlan, InspectionItem, TestPlan, TestCase,
    Inspection, Defect,
)
from .base import PlanningAPITestBase


class InspectionTestPlanningAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-I1', project_type=self.project_type,
            project_location=self.location_01, project_name='Inspect Tower',
        )
        self.hrm_patcher = patch('sync_consumer.utils.HRMServiceClient')
        self.hrm_patcher.start()

    def tearDown(self):
        self.hrm_patcher.stop()
        super().tearDown()

    # ---------- inspection plan + items ----------
    def test_inspection_plan_and_items(self):
        url = reverse('project_management:quality-inspection-plan-create-plan')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'title': 'Pour Inspection',
                                   'inspection_type': 'in_process'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        pid = r.data['id']

        add = reverse('project_management:quality-inspection-plan-add-item', kwargs={'pk': pid})
        ir = self.client.post(add, {'description': 'Check slump', 'method': 'test', 'sequence': 1}, format='json')
        self.assertEqual(ir.status_code, status.HTTP_201_CREATED, ir.data)

        get = reverse('project_management:quality-inspection-plan-get-plan', kwargs={'pk': pid})
        dr = self.client.get(get)
        self.assertEqual(len(dr.data['items']), 1)

    # ---------- test plan + cases ----------
    def test_test_plan_and_cases(self):
        url = reverse('project_management:quality-test-plan-create-plan')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'title': 'Load Test', 'test_type': 'performance'},
                             format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        pid = r.data['id']
        add = reverse('project_management:quality-test-plan-add-case', kwargs={'pk': pid})
        cr = self.client.post(add, {'title': 'Max load', 'expected_result': 'No deflection > 5mm'}, format='json')
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED, cr.data)
        self.assertTrue(cr.data['code'].startswith('TC-'))

    # ---------- inspection execution + auto-defect ----------
    def test_passed_inspection_no_defect(self):
        url = reverse('project_management:quality-inspection-create-inspection')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'result': 'accepted',
                                   'inspection_date': '2026-06-20'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertNotIn('spawned_defect', r.data)
        self.assertEqual(Defect.objects.count(), 0)

    def test_failed_inspection_spawns_defect(self):
        url = reverse('project_management:quality-inspection-create-inspection')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'result': 'rejected',
                                   'inspection_date': '2026-06-20', 'remarks': 'Honeycombing'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertIn('spawned_defect', r.data)
        self.assertEqual(Defect.objects.count(), 1)
        defect = Defect.objects.first()
        self.assertEqual(defect.found_in, 'inspection')
        self.assertEqual(defect.severity, 'major')
        self.assertEqual(str(defect.object_id), r.data['id'])

    def test_auto_defect_can_be_disabled(self):
        url = reverse('project_management:quality-inspection-create-inspection')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'result': 'rework',
                                   'inspection_date': '2026-06-20', 'auto_defect': False}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertEqual(Defect.objects.count(), 0)

    def test_update_to_failing_spawns_defect_once(self):
        url = reverse('project_management:quality-inspection-create-inspection')
        created = self.client.post(url, {'company_id': self.company_01.pk, 'result': 'accepted',
                                         'inspection_date': '2026-06-20'}, format='json')
        iid = created.data['id']
        upd = reverse('project_management:quality-inspection-update-inspection', kwargs={'pk': iid})
        self.client.patch(upd, {'result': 'rejected'}, format='json')
        self.assertEqual(Defect.objects.count(), 1)
        # a second update staying failing does not spawn another
        self.client.patch(upd, {'remarks': 'still bad'}, format='json')
        self.assertEqual(Defect.objects.count(), 1)

    @patch('inventory_management.quality_control.models.QCInspection.objects')
    def test_linked_qc_ref_resolved_in_detail(self, mock_qs):
        class _QC:
            qc_no = 'TCL-QC-260601-001'
            status = 'APPROVED'
        mock_qs.filter.return_value.first.return_value = _QC()
        url = reverse('project_management:quality-inspection-create-inspection')
        r = self.client.post(url, {'company_id': self.company_01.pk, 'result': 'accepted',
                                   'linked_qc_ref': '11111111-1111-1111-1111-111111111111'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertIsNotNone(r.data.get('linked_qc'))
        self.assertEqual(r.data['linked_qc']['qc_no'], 'TCL-QC-260601-001')
