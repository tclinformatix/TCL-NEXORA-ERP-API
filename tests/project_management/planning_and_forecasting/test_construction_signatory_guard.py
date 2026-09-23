"""
Submitting a construction document with no approval chain configured.

Every sibling submit path (risk / quality / stakeholder / scope) turns a missing
``ERPSignatoryEngine`` into an actionable ``ValidationError``. The construction
documents let the ``DoesNotExist`` escape instead, so the user got a bare 500
reading "Unexpected error. Requested object was not found." — which says nothing
about the approval chain that actually needs configuring.
"""

from datetime import date

from rest_framework import status

from project_management.models import ProjectType, Project
from project_management.planning_and_forecasting.models import Contract

from .base import PlanningAPITestBase


class ContractSubmitWithoutSignatoryEngineTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        project_type = ProjectType.objects.create(company=self.company_01, type_name='Construction')
        self.project = Project.objects.create(
            project_code='SIG-001', project_type=project_type,
            project_location=self.location_01, project_name='Signatory Guard',
        )
        self.contract = Contract.objects.create(
            company=self.company_01, project=self.project, contract_no='CON-SIG-001',
            title='Guard Test', contract_type='item_rate', contract_value=1000000,
            status='draft', start_date=date.today(),
        )

    def _submit_url(self):
        return f'/api/project-management/construction/contracts/{self.contract.pk}/submit-contract/'

    def test_submit_without_engine_is_a_clean_400(self):
        response = self.client.post(self._submit_url(), {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST, response.data)
        self.assertIn('signatory engine', str(response.data).lower())

    def test_submit_without_engine_leaves_the_contract_in_draft(self):
        self.client.post(self._submit_url(), {}, format='json')
        self.contract.refresh_from_db()
        # submit() is atomic, so the interim save to 'submitted' must roll back.
        self.assertEqual(self.contract.status, 'draft')
