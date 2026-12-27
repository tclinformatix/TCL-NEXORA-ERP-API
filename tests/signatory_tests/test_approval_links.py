"""
Where an approval notification sends the approver, and what happens when it cannot send them anywhere.

The construction routes pointed at pages the frontend does not have, and the project-scoped ones
needed a ``project_code`` nobody supplied, which raised out of the submission itself.
"""
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.contenttypes.models import ContentType
from django.test import SimpleTestCase
from django.urls import reverse
from rest_framework import status

from project_management.models import Project, ProjectType
from project_management.planning_and_forecasting.construction_contract.utils import ContractUtils
from project_management.planning_and_forecasting.models import (
    AuditFinding, Contract, DecisionLog, Defect, NonConformanceReport, Risk, RiskResponse,
)
from project_management.planning_and_forecasting.quality_feature.utils import NCRUtils
from system_manager.signatory_layer.models import (
    DOCUMENTS_WITHOUT_A_PAGE, NOTIFICATION_APPROVAL_LINK_DICT, ERPSignatoryApproval, ERPSignatoryEngine,
    ERPSignatoryLayer, approval_link,
)
from tests.project_management.planning_and_forecasting.base import PlanningAPITestBase

HRM_POST = 'sync_consumer.utils.HRMServiceClient.post'


class ApprovalLinkTemplateTests(SimpleTestCase):

    def test_construction_documents_open_the_pages_the_frontend_has(self):
        task = SimpleNamespace(pk=7)
        for name, slug in {
            'Contract': 'contracts', 'Variation Order': 'vo', 'Interim Payment Certificate': 'ipc',
            'Subcontractor RA Bill': 'ra', 'WIP Relief Document': 'wip-relief',
        }.items():
            with self.subTest(name):
                self.assertEqual(approval_link(task, name, 3),
                                 f'planning-forecasting/construction/{slug}/7?company_id=3')

    def test_every_template_renders_with_full_context(self):
        project = SimpleNamespace(project_code='P1')
        task = SimpleNamespace(pk=7, project=project, risk=SimpleNamespace(pk=9, project=project))
        for name in NOTIFICATION_APPROVAL_LINK_DICT:
            with self.subTest(name):
                self.assertTrue(approval_link(task, name, 3))
                self.assertNotIn(name, DOCUMENTS_WITHOUT_A_PAGE)

    def test_no_link_rather_than_an_error(self):
        task = SimpleNamespace(pk=7, project=None)
        for name in ('Audit Finding', 'Risk', 'Never Heard Of It'):
            with self.subTest(name):
                self.assertEqual(approval_link(task, name, 3), '')


class ApprovalNotificationTests(PlanningAPITestBase):

    def setUp(self):
        super().setUp()
        self.approver = EmployeeFactory('EMP-APP')
        self.project = Project.objects.create(
            project_code='LINK-1', project_name='Links', project_location=self.location_01,
            project_type=ProjectType.objects.create(company=self.company_01, type_name='Construction'))
        self.risk = self.make_risk()
        patcher = patch(HRM_POST)
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    def make_risk(self, **kw):
        return Risk.objects.create(**{
            'company': self.company_01, 'risk_ref': 'RISK-1', 'project': self.project, 'title': 'Flood',
            'probability_level': 1, 'impact_level': 1, 'created_by': self.employee_01, **kw})

    def engine(self, model):
        engine = ERPSignatoryEngine.objects.create(
            company=self.company_01, task_content_type=ContentType.objects.get_for_model(model))
        ERPSignatoryLayer.objects.create(engine=engine, layer_number=1, name='1').signatories.add(self.approver)
        return engine

    def submit(self, route, pk, data=None):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(
                reverse(f'project_management:{route}', kwargs={'pk': str(pk)}), data or {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(self.post.call_count, 1)
        payload = self.post.call_args.args[1]
        self.assertEqual(payload['employee_id'], self.approver.employee_id)
        return payload['link']

    def test_risk_response_submits_and_links_under_its_risk(self):
        self.engine(RiskResponse)
        response = RiskResponse.objects.create(
            risk=self.risk, response_kind='mitigation', action_description='Dam')
        self.assertEqual(
            self.submit('risk-response-submit', response.pk),
            f'planning-forecasting/projects/LINK-1/risks/{self.risk.pk}/responses/{response.pk}')

    def test_audit_finding_submits_without_a_link(self):
        self.engine(AuditFinding)
        finding = AuditFinding.objects.create(
            company=self.company_01, finding_ref='AF-1', audit_title='ISO', finding='Missing records')
        self.assertEqual(self.submit('quality-audit-finding-submit', finding.pk), '')

    def test_ncr_links_through_the_defect_it_was_raised_on(self):
        self.engine(NonConformanceReport)
        defect = Defect.objects.create(
            company=self.company_01, defect_ref='D-1', title='Crack', content_object=self.project)
        ncr = NonConformanceReport.objects.create(
            company=self.company_01, ncr_ref='NCR-1', description='x', linked_defect=defect)
        self.assertEqual(
            self.submit('quality-ncr-submit-disposition', ncr.pk, {'disposition': 'rework'}),
            f'planning-forecasting/projects/LINK-1/ncrs/{ncr.pk}')

    def test_ncr_without_a_project_still_submits_and_tells_its_creator(self):
        self.engine(NonConformanceReport)
        ncr = NonConformanceReport.objects.create(
            company=self.company_01, ncr_ref='NCR-2', description='x', created_by=self.employee_01)
        self.assertEqual(self.submit('quality-ncr-submit-disposition', ncr.pk, {'disposition': 'rework'}), '')
        self.post.reset_mock()
        NCRUtils.post_disposition_approval(ncr.pk)
        self.assertEqual(self.post.call_args.args[1]['employee_id'], 'EMP-001')

    def test_decision_without_a_project_tells_its_creator(self):
        from project_management.planning_and_forecasting.stakeholder_feature.utils import DecisionLogUtils
        decision = DecisionLog.objects.create(
            company=self.company_01, decision_ref='DEC-1', title='Go', created_by=self.employee_01)
        DecisionLogUtils._notify_requester(decision, self.employee_01, 'Decision Log', 't', 'd')
        self.assertEqual(self.post.call_args.args[1]['link'], '')

    def test_contract_creator_hears_about_the_approval(self):
        contract = Contract.objects.create(
            company=self.company_01, project=self.project, contract_no='C-1', title='C', contract_value=1,
            created_by=self.employee_01, status='submitted')
        ContractUtils.post_contract_approval(contract.pk)
        payload = self.post.call_args.args[1]
        self.assertEqual(payload['employee_id'], 'EMP-001')
        self.assertEqual(payload['link'], f'planning-forecasting/construction/contracts/{contract.pk}'
                                          f'?company_id={self.company_01.pk}')


class PlanningReminderLinkTests(PlanningAPITestBase):
    """Reminders open the project workspace, or carry no link when there is no page for them."""

    def setUp(self):
        super().setUp()
        self.project = Project.objects.create(
            project_code='REM-1', project_name='Reminders', project_location=self.location_01,
            project_type=ProjectType.objects.create(company=self.company_01, type_name='Construction'))
        patcher = patch(HRM_POST)
        self.post = patcher.start()
        self.addCleanup(patcher.stop)

    def links(self):
        return {call.args[1]['link'] for call in self.post.call_args_list}

    def test_risk_review(self):
        from project_management.planning_and_forecasting.tasks import risk_review_reminder_task
        common = {'company': self.company_01, 'title': 'R', 'probability_level': 1, 'impact_level': 1,
                  'status': 'assessed', 'owner': self.employee_01, 'next_review_date': '2026-01-01'}
        risk = Risk.objects.create(risk_ref='R-1', project=self.project, **common)
        Risk.objects.create(risk_ref='R-2', **common)
        risk_review_reminder_task.run()
        self.assertEqual(self.links(), {f'planning-forecasting/projects/REM-1/risks/{risk.pk}', ''})

    def test_overdue_meeting_action(self):
        from django.utils.timezone import now
        from project_management.planning_and_forecasting.models import Meeting, MeetingActionItem
        from project_management.planning_and_forecasting.tasks import meeting_action_item_reminder_task
        meeting = Meeting.objects.create(
            company=self.company_01, project=self.project, title='M', scheduled_at=now())
        MeetingActionItem.objects.create(
            meeting=meeting, description='Do', owner=self.employee_01, due_date='2026-01-01')
        meeting_action_item_reminder_task.run()
        self.assertEqual(self.links(), {f'planning-forecasting/projects/REM-1/meetings/{meeting.pk}'})

    def test_overdue_defect_has_no_page(self):
        from project_management.planning_and_forecasting.tasks import quality_overdue_reminder_task
        Defect.objects.create(
            company=self.company_01, defect_ref='D-9', title='Crack', content_object=self.project,
            assigned_to=self.employee_01, due_date='2026-01-01')
        quality_overdue_reminder_task.run()
        self.assertEqual(self.links(), {''})


def EmployeeFactory(employee_id):
    from snapshot.models import EmployeeModelSnapshot
    return EmployeeModelSnapshot.objects.create(
        employee_id=employee_id, employee_full_name=employee_id, employee_status='active',
        company_reference_id='1')
