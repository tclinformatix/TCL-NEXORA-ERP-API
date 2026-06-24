"""
API tests for Phase 7 · Part 5 — NCR + CAPA + Audit Findings + signatory hooks.

Mirrors test_budget_approval / test_risk_approval: there is no engine configured
in the test DB, so submit endpoints 400; the signatory post-resolution hooks are
exercised directly (they are what the engine calls on final approval/rejection).
"""
from django.urls import reverse
from rest_framework import status

from project_management.planning_and_forecasting.models import (
    NonConformanceReport, CorrectivePreventiveAction, AuditFinding, RootCauseAnalysis,
)
from project_management.planning_and_forecasting.quality_feature.utils import NCRUtils, AuditFindingUtils
from .base import PlanningAPITestBase


class NCRCAPAAuditAPITests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.mock_validate.return_value = {**self.mock_validate.return_value, 'employee_id': 'EMP-001'}

    # ---------- NCR ----------
    def _create_ncr(self, severity='major'):
        url = reverse('project_management:quality-ncr-create-ncr')
        return self.client.post(url, {'company_id': self.company_01.pk, 'description': 'Out-of-tolerance weld',
                                      'severity': severity}, format='json')

    def test_ncr_create_autocode(self):
        r = self._create_ncr()
        self.assertEqual(r.status_code, status.HTTP_201_CREATED, r.data)
        self.assertTrue(r.data['ncr_ref'].startswith('NCR-'))
        self.assertEqual(r.data['status'], 'open')

    def test_submit_disposition_without_engine_400(self):
        ncr_id = self._create_ncr().data['id']
        url = reverse('project_management:quality-ncr-submit-disposition', kwargs={'pk': ncr_id})
        r = self.client.post(url, {'disposition': 'rework'}, format='json')
        self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('signatory engine', r.data['error'].lower())
        # No engine ⇒ the atomic submit rolls back: the NCR stays open, undispositioned.
        ncr = NonConformanceReport.objects.get(pk=ncr_id)
        self.assertEqual(ncr.status, 'open')
        self.assertIsNone(ncr.disposition)

    def test_disposition_approval_hook_capa_pending(self):
        ncr = NonConformanceReport.objects.create(
            company=self.company_01, ncr_ref='NCR-0001', description='x', severity='major',
            disposition='rework', status='under_review',
        )
        NCRUtils.post_disposition_approval(ncr.pk)
        ncr.refresh_from_db()
        self.assertEqual(ncr.status, 'capa_pending')

    def test_disposition_approval_hook_use_as_is(self):
        ncr = NonConformanceReport.objects.create(
            company=self.company_01, ncr_ref='NCR-0002', description='x', severity='minor',
            disposition='use_as_is', status='under_review',
        )
        NCRUtils.post_disposition_approval(ncr.pk)
        ncr.refresh_from_db()
        self.assertEqual(ncr.status, 'disposition_approved')

    def test_close_major_requires_rca(self):
        ncr_id = self._create_ncr(severity='major').data['id']
        close_url = reverse('project_management:quality-ncr-close', kwargs={'pk': ncr_id})
        blocked = self.client.post(close_url, {}, format='json')
        self.assertEqual(blocked.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('root-cause', blocked.data['error'].lower())

        # attach an RCA via the shared risk/rca endpoint, then close succeeds
        rca_url = reverse('project_management:risk-rca-create-rca')
        self.client.post(rca_url, {'target_type': 'ncr', 'target_id': ncr_id, 'method': '5whys',
                                   'root_cause': 'bad torque'}, format='json')
        ok = self.client.post(close_url, {}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ok.data['status'], 'closed')
        self.assertTrue(ok.data['prompt_lesson'])

    def test_minor_ncr_closes_without_rca(self):
        ncr_id = self._create_ncr(severity='minor').data['id']
        close_url = reverse('project_management:quality-ncr-close', kwargs={'pk': ncr_id})
        ok = self.client.post(close_url, {}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK, ok.data)
        self.assertEqual(ok.data['status'], 'closed')

    # ---------- CAPA ----------
    def test_capa_create_and_verify(self):
        ncr_id = self._create_ncr().data['id']
        c_url = reverse('project_management:quality-capa-create-capa')
        cr = self.client.post(c_url, {'company_id': self.company_01.pk, 'action_kind': 'corrective',
                                      'description': 'Re-train welders', 'source_type': 'nonconformancereport',
                                      'source_id': ncr_id}, format='json')
        self.assertEqual(cr.status_code, status.HTTP_201_CREATED, cr.data)
        self.assertTrue(cr.data['capa_ref'].startswith('CAPA-'))
        capa_id = cr.data['id']

        v_url = reverse('project_management:quality-capa-verify-effectiveness', kwargs={'pk': capa_id})
        vr = self.client.post(v_url, {'effectiveness_result': 'effective',
                                      'effectiveness_check': 'No recurrence in 90 days'}, format='json')
        self.assertEqual(vr.status_code, status.HTTP_200_OK, vr.data)
        self.assertEqual(vr.data['effectiveness_result'], 'effective')
        self.assertEqual(vr.data['status'], 'verified')

    # ---------- Audit Finding ----------
    def test_audit_finding_create_and_approval_hook(self):
        a_url = reverse('project_management:quality-audit-finding-create-finding')
        ar = self.client.post(a_url, {'company_id': self.company_01.pk, 'audit_title': 'ISO surveillance',
                                      'finding': 'Calibration records missing', 'finding_type': 'major_nc'},
                             format='json')
        self.assertEqual(ar.status_code, status.HTTP_201_CREATED, ar.data)
        self.assertTrue(ar.data['finding_ref'].startswith('AF-'))
        fid = ar.data['id']

        # submit without engine → 400
        s_url = reverse('project_management:quality-audit-finding-submit', kwargs={'pk': fid})
        sr = self.client.post(s_url, {}, format='json')
        self.assertEqual(sr.status_code, status.HTTP_400_BAD_REQUEST)

        # approval hook closes it
        AuditFindingUtils.post_finding_approval(fid)
        self.assertEqual(AuditFinding.objects.get(pk=fid).status, 'closed')
