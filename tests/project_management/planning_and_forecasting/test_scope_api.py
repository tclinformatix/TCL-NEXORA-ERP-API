"""
API + business-logic tests for Scope Management: baselines, deliverables,
scope items, change requests, and the signatory post-resolution hooks
(approve a baseline, materialise a CR into a new baseline revision).
"""
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import (
    ScopeBaseline, Deliverable, ScopeItem, ScopeChangeRequest, ScopeChangeLine,
)
from project_management.planning_and_forecasting.scope_feature.utils import ScopeUtils
from .base import PlanningAPITestBase


class ScopeManagementTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='PROJ-SC1', project_type=self.project_type,
            project_location=self.location_01, project_name='Scope Tower',
        )

    # ---------- baseline ----------
    def _create_baseline(self, title='Initial Scope'):
        url = reverse('project_management:planning-scope-create-baseline')
        return self.client.post(url, {'project': 'PROJ-SC1', 'title': title, 'created_by': self.employee_01.pk}, format='json')

    def test_create_baseline_autoversions(self):
        r1 = self._create_baseline('v1')
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED, r1.data)
        self.assertEqual(r1.data['version_no'], 1)
        r2 = self._create_baseline('v2')
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED, r2.data)
        self.assertEqual(r2.data['version_no'], 2)

    def test_add_deliverable_and_scope_item(self):
        baseline_id = self._create_baseline().data['id']

        d_url = reverse('project_management:planning-deliverable-create-deliverable')
        dr = self.client.post(d_url, {'scope_baseline': baseline_id, 'name': 'Foundation', 'deliverable_type': 'product'}, format='json')
        self.assertEqual(dr.status_code, status.HTTP_201_CREATED, dr.data)
        # Deliverable._generate_code(): {PRJ3}-{TYPE3}-DLV-{seq:04d}, per baseline+type
        self.assertEqual(dr.data['code'], 'PRO-PRO-DLV-0001')

        si_url = reverse('project_management:planning-scope-item-create-scope-item')
        sr = self.client.post(si_url, {'scope_baseline': baseline_id, 'name': 'Excavation', 'inclusion': 'in_scope'}, format='json')
        self.assertEqual(sr.status_code, status.HTTP_201_CREATED, sr.data)
        self.assertTrue(sr.data['code'].startswith('SI-'))
        self.assertEqual(ScopeItem.objects.filter(scope_baseline_id=baseline_id).count(), 1)

    def test_submit_without_engine_returns_400(self):
        baseline_id = self._create_baseline().data['id']
        si_url = reverse('project_management:planning-scope-item-create-scope-item')
        self.client.post(si_url, {'scope_baseline': baseline_id, 'name': 'Item'}, format='json')
        submit_url = reverse('project_management:planning-scope-submit', kwargs={'pk': baseline_id})
        resp = self.client.post(submit_url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', resp.data['error'].lower())

    def test_submit_empty_baseline_blocked(self):
        baseline_id = self._create_baseline().data['id']
        submit_url = reverse('project_management:planning-scope-submit', kwargs={'pk': baseline_id})
        resp = self.client.post(submit_url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cannot_edit_item_when_not_draft(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Approved', status='approved')
        si_url = reverse('project_management:planning-scope-item-create-scope-item')
        resp = self.client.post(si_url, {'scope_baseline': str(baseline.id), 'name': 'Late item'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_freeze_requires_approved(self):
        baseline_id = self._create_baseline().data['id']
        freeze_url = reverse('project_management:planning-scope-freeze', kwargs={'pk': baseline_id})
        resp = self.client.post(freeze_url)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_set_current_and_freeze_flow(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Approved', status='approved')
        # freeze
        freeze_url = reverse('project_management:planning-scope-freeze', kwargs={'pk': str(baseline.id)})
        fr = self.client.post(freeze_url)
        self.assertEqual(fr.status_code, status.HTTP_200_OK, fr.data)
        self.assertEqual(fr.data['status'], 'frozen')
        # set current
        sc_url = reverse('project_management:planning-scope-set-current', kwargs={'pk': str(baseline.id)})
        sr = self.client.post(sc_url)
        self.assertEqual(sr.status_code, status.HTTP_200_OK, sr.data)
        self.assertTrue(sr.data['is_current'])

    # ---------- change request ----------
    def test_create_cr_and_add_line(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Frozen', status='frozen', is_current=True)
        cr_url = reverse('project_management:planning-scope-cr-create-change-request')
        cr = self.client.post(cr_url, {
            'scope_baseline': str(baseline.id), 'title': 'Add balcony', 'change_type': 'addition',
            'requested_by': self.employee_01.pk,
        }, format='json')
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED, cr.data)
        self.assertTrue(cr.data['cr_number'].startswith('CR-PROJ-SC1-'))

        line_url = reverse('project_management:planning-scope-cr-add-line', kwargs={'pk': cr.data['id']})
        lr = self.client.post(line_url, {'action': 'add', 'proposed_payload': {'name': 'Balcony', 'inclusion': 'in_scope'}}, format='json')
        self.assertEqual(lr.status_code, status.HTTP_201_CREATED, lr.data)

    # ---------- signatory post-resolution hooks (business logic) ----------
    def test_post_baseline_approval_sets_approved(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Pending', status='submitted')
        ScopeUtils.post_baseline_approval(baseline.id)
        baseline.refresh_from_db()
        self.assertEqual(baseline.status, 'approved')
        self.assertIsNotNone(baseline.approved_at)

    def test_post_baseline_rejection_sets_rejected(self):
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Pending', status='submitted')
        ScopeUtils.post_baseline_rejection(baseline.id)
        baseline.refresh_from_db()
        self.assertEqual(baseline.status, 'rejected')

    def test_post_cr_approval_materialises_new_baseline(self):
        # Frozen, current baseline with one deliverable + two scope items.
        baseline = ScopeBaseline.objects.create(project=self.project, version_no=1, title='Base', status='frozen', is_current=True)
        deliverable = Deliverable.objects.create(scope_baseline=baseline, project=self.project, name='D1', code='DEL-001')
        item_keep = ScopeItem.objects.create(scope_baseline=baseline, deliverable=deliverable, code='SI-001', name='Keep me')
        item_remove = ScopeItem.objects.create(scope_baseline=baseline, code='SI-002', name='Remove me')

        cr = ScopeChangeRequest.objects.create(
            project=self.project, scope_baseline=baseline, cr_number='CR-PROJ-SC1-001',
            title='Restructure', change_type='modification', requested_by=self.employee_01,
        )
        ScopeChangeLine.objects.create(change_request=cr, action='add', proposed_payload={'name': 'Brand new', 'inclusion': 'in_scope'})
        ScopeChangeLine.objects.create(change_request=cr, action='remove', target_scope_item=item_remove)
        ScopeChangeLine.objects.create(change_request=cr, action='modify', target_scope_item=item_keep, proposed_payload={'name': 'Kept and renamed'})

        ScopeUtils.post_cr_approval(cr.id)

        cr.refresh_from_db()
        baseline.refresh_from_db()
        self.assertEqual(cr.status, 'implemented')
        self.assertIsNotNone(cr.resulting_baseline)
        # Old baseline superseded and no longer current.
        self.assertEqual(baseline.status, 'superseded')
        self.assertFalse(baseline.is_current)
        # New baseline is current, version 2, and reflects the applied lines.
        new_baseline = cr.resulting_baseline
        self.assertEqual(new_baseline.version_no, 2)
        self.assertTrue(new_baseline.is_current)
        names = set(new_baseline.scope_items.values_list('name', flat=True))
        self.assertIn('Brand new', names)          # add applied
        self.assertIn('Kept and renamed', names)    # modify applied
        self.assertNotIn('Remove me', names)        # remove applied
        # All CR lines marked applied.
        self.assertTrue(all(cr.lines.values_list('applied', flat=True)))
