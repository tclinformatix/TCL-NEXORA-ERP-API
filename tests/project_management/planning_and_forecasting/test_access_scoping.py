"""
Access scoping: a user sees only the data assigned to them.

Two regressions are locked down here.

1. ``SystemManager.validate_user_access`` wrapped its whole body in
   ``except Exception: return model.objects.filter(pk=pk).first()``. The
   "Permission Denied" raise lived inside that ``try``, so the denial was caught
   by its own handler and the row was returned UNSCOPED. The helper could never
   deny, and it is used in ~91 places across the ERP.

2. Planning reads were company-scoped but not location-scoped. The project
   picker is location-scoped, so a project the caller could not be offered was
   still readable by passing its code straight to a per-project endpoint.
"""
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import Risk, RiskMatrixConfig
from snapshot.models import LocationModelSnapshot
from system_manager.utils.system_manager_utils import SystemManager

from .base import PlanningAPITestBase

PROB = [{'level': i, 'label': f'P{i}', 'value': v} for i, v in
        [(1, 0.1), (2, 0.3), (3, 0.5), (4, 0.7), (5, 0.9)]]
IMPACT = [{'level': i, 'label': f'I{i}', 'value': v} for i, v in
          [(1, 10), (2, 20), (3, 40), (4, 70), (5, 100)]]


class AccessScopingTestCase(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.project_type = ProjectType.objects.create(company=self.company_01, type_name='Civil')
        self.project = Project.objects.create(
            project_code='PROJ-SCOPE', project_type=self.project_type,
            project_location=self.location_01, project_name='In scope')
        RiskMatrixConfig.objects.create(
            company=self.company_01, name='Default', probability_levels=PROB,
            impact_levels=IMPACT, scoring='multiplicative', is_default=True,
            threshold_low=Decimal('0'), threshold_medium=Decimal('15'),
            threshold_high=Decimal('35'), threshold_critical=Decimal('60'))
        self.risk = Risk.objects.create(
            company=self.company_01, risk_ref='SCOPE-R1', project=self.project,
            level='project', title='Visible risk', probability_level=3, impact_level=3,
            status='assessed', priority='medium', identified_date=date(2026, 1, 10),
            inherent_score=Decimal('20'), residual_score=Decimal('15'))

    # ---- 1. validate_user_access must fail closed ----------------------------
    def test_validate_user_access_denies_another_companys_record(self):
        with self.assertRaises(ValidationError):
            SystemManager.validate_user_access(Risk, self.risk.pk, [self.company_02])

    def test_validate_user_access_still_returns_in_scope_record(self):
        found = SystemManager.validate_user_access(Risk, self.risk.pk, [self.company_01])
        self.assertEqual(found.pk, self.risk.pk)

    def test_validate_user_access_denies_a_missing_row_rather_than_returning_none(self):
        """A non-existent id answers exactly like an out-of-scope one, so the
        response cannot be used to probe which ids exist."""
        import uuid
        with self.assertRaises(ValidationError):
            SystemManager.validate_user_access(Risk, uuid.uuid4(), [self.company_01])

    # ---- 2. per-project reads are location-scoped ----------------------------
    def _fetch_risks(self):
        return self.client.get(reverse('project_management:risk-register-fetch-risks'),
                               {'company_id': self.company_01.id,
                                'project': self.project.project_code})

    def test_risk_register_visible_in_the_users_own_location(self):
        resp = self._fetch_risks()
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual([r['risk_ref'] for r in resp.data['results']], ['SCOPE-R1'])

    def test_risk_register_hidden_when_the_user_holds_no_location(self):
        self.mock_location.return_value = (None, [])
        resp = self._fetch_risks()
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['results'], [])

    def test_risk_register_hidden_from_a_user_at_a_different_location(self):
        other_location = LocationModelSnapshot.objects.create(
            reference_id="9", company_reference_id="1",
            company_name="Tanvir Constructions Ltd", location_name="Far Site")
        self.mock_location.return_value = (other_location, [other_location])
        resp = self._fetch_risks()
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertEqual(resp.data['results'], [])
