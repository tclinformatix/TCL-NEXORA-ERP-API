"""
ERP's half of the HRM signatory bridge.

ERP decides whether a signatory may still act on an HRM task by reading
``HRMTaskSnapshot.status``. Nothing wrote it after create-approvals set ``pending``, so a
chain that had resolved — or a payroll run HRM had already paid — stayed approvable. These
pin that ERP now records its own decisions, accepts HRM's closing statuses without
disturbing the snapshot, refuses action (overrides included) on a closed task, and retries
the callback that tells HRM a decision was made.
"""

from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from io import StringIO

from hrm_bridge import utils as bridge
from hrm_bridge.models import HRMTaskSnapshot, HRMTaskType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from sync_consumer.services import SyncService
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from system_manager.signatory_layer.models import ERPSignatoryApproval


class HRMBridgeTestCase(TestCase):

    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            reference_id='HB01', reference_source='hrm', company_name='Bridge Co',
            company_short_name='BC',
        )
        self.first = self._employee('HB-E1', 'First Signatory')
        self.second = self._employee('HB-E2', 'Second Signatory')
        self.task_type = HRMTaskType.objects.create(key='employee_loan', label='Employee Loan')
        self.snapshot = HRMTaskSnapshot.objects.create(
            task_type=self.task_type, hrm_object_id='7', company=self.company,
            status='pending', payload={'amount': '20000.00'},
        )
        self.content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)

    def _employee(self, employee_id, name):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name, employee_status='Active',
            company_reference_id='HB01', company_name='Bridge Co',
        )

    def _layer(self, sequence, approver, status='Pending', acted_minutes_ago=None):
        approval = ERPSignatoryApproval._make_approval_row(
            self.content_type, self.snapshot, None, 'signatory', sequence, approver,
            status=status,
        )
        if acted_minutes_ago is not None:
            approval.action_by = approver
            approval.action_by_employee_id = approver.employee_id
            approval.action_at = timezone.now() - timezone.timedelta(minutes=acted_minutes_ago)
            approval.save()
        return approval

    def _status(self):
        self.snapshot.refresh_from_db()
        return self.snapshot.status


class StatusOnlyUpsertTests(HRMBridgeTestCase):

    def _push(self, **overrides):
        data = {'task_type': 'employee_loan', 'hrm_object_id': '7', 'company_id': 'HB01',
                'status': 'paid', 'status_only': True}
        data.update(overrides)
        return SyncService().upsert_hrm_task(data)

    def test_updates_only_the_status(self):
        self.assertEqual(self._push(), 'updated')

        self.snapshot.refresh_from_db()
        self.assertEqual(self.snapshot.status, 'paid')
        self.assertEqual(self.snapshot.payload, {'amount': '20000.00'})

    def test_never_creates_a_snapshot(self):
        self.assertEqual(self._push(hrm_object_id='999'), 'skipped')

        self.assertFalse(HRMTaskSnapshot.objects.filter(hrm_object_id='999').exists())

    def test_an_unknown_status_is_an_error_not_a_silent_pending(self):
        with self.assertRaises(ValueError):
            self._push(status='settled')
        self.assertEqual(self._status(), 'pending')


class ChainOutcomeTests(HRMBridgeTestCase):

    def test_no_approvals_is_pending(self):
        self.assertEqual(bridge.chain_outcome(self.snapshot), ('Pending', None))

    def test_a_chain_with_a_pending_layer_is_pending(self):
        self._layer(1, self.first, 'Approved', acted_minutes_ago=5)
        self._layer(2, self.second)

        self.assertEqual(bridge.chain_outcome(self.snapshot), ('Pending', None))

    def test_every_layer_approved_names_the_last_actor(self):
        self._layer(1, self.first, 'Approved', acted_minutes_ago=5)
        self._layer(2, self.second, 'Approved', acted_minutes_ago=1)

        self.assertEqual(bridge.chain_outcome(self.snapshot), ('Approved', 'HB-E2'))

    def test_the_latest_action_being_a_rejection_is_rejected(self):
        self._layer(1, self.first, 'Rejected', acted_minutes_ago=1)
        self._layer(2, self.second)

        self.assertEqual(bridge.chain_outcome(self.snapshot), ('Rejected', 'HB-E1'))

    def test_a_last_layer_override_approves_over_an_earlier_rejection(self):
        self._layer(1, self.first, 'Rejected', acted_minutes_ago=5)
        self._layer(2, self.second, 'Approved', acted_minutes_ago=1)

        self.assertEqual(bridge.chain_outcome(self.snapshot), ('Approved', 'HB-E2'))


class DecisionsAreRecordedTests(HRMBridgeTestCase):

    @mock.patch('hrm_bridge.utils.notify_hrm')
    def test_final_approval_records_approved(self, notify):
        ERPSignatoryApprovalUtils.post_signatory_approval_business_logic(
            self.content_type, str(self.snapshot.pk), 'HB-E2',
        )

        self.assertEqual(self._status(), 'approved')
        notify.assert_called_once()

    @mock.patch('hrm_bridge.utils.notify_hrm')
    def test_rejection_records_rejected(self, notify):
        ERPSignatoryApprovalUtils.post_signatory_reject_business_logic(
            self.content_type, str(self.snapshot.pk),
        )

        self.assertEqual(self._status(), 'rejected')
        notify.assert_called_once()


class ClosedTasksRefuseActionTests(HRMBridgeTestCase):
    """What stops a signatory approving a payroll run HRM has already paid."""

    def setUp(self):
        super().setUp()
        self.approval = self._layer(1, self.first)
        bridge.mark_snapshot_status(self.snapshot.pk, 'paid')

    def test_a_layer_cannot_be_approved(self):
        with self.assertRaisesMessage(ValidationError, 'Already paid'):
            self.approval.approve(self.first)

    def test_a_layer_cannot_be_rejected(self):
        with self.assertRaisesMessage(ValidationError, 'Already paid'):
            self.approval.reject(self.first)

    def test_an_override_cannot_approve(self):
        with self.assertRaisesMessage(ValidationError, 'Already paid'):
            ERPSignatoryApproval.override_approve(self.snapshot, self.first)

    def test_an_override_cannot_reject(self):
        with self.assertRaisesMessage(ValidationError, 'Already paid'):
            ERPSignatoryApproval.override_reject(self.snapshot, self.first)


class HRMVetoesApprovalTests(HRMBridgeTestCase):
    """HRM can refuse an approval of its own task — e.g. an advance whose salary is paid."""

    REASON = "The salary for June 2026 has already been disbursed."

    def setUp(self):
        super().setUp()
        from system_manager.signatory_layer.models import ERPSignatoryEngine
        ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=self.content_type, task_type=self.task_type,
        )
        self.approval = self._layer(1, self.first)
        for patcher in (mock.patch('hrm_bridge.utils.HRMServiceClient'),
                        mock.patch.object(ERPSignatoryApproval, 'notify_current_layer')):
            patcher.start()
            self.addCleanup(patcher.stop)
        import hrm_bridge.utils
        self.client_class = hrm_bridge.utils.HRMServiceClient

    def _hrm_answers(self, body):
        self.client_class.return_value.post.return_value = mock.Mock(json=lambda: body)

    def test_a_refused_layer_approval_raises_hrms_reason(self):
        self._hrm_answers({'allowed': False, 'reason': self.REASON})

        with self.assertRaisesMessage(ValidationError, self.REASON):
            self.approval.approve(self.first)
        self.approval.refresh_from_db()
        self.assertEqual(self.approval.status, 'Pending')
        endpoint, payload = self.client_class.return_value.post.call_args.args
        self.assertEqual(endpoint, bridge.APPROVAL_PRECHECK_ENDPOINT)
        self.assertEqual(payload, {'task_type': 'employee_loan', 'hrm_object_id': '7'})

    def test_a_refused_override_raises_hrms_reason(self):
        self._hrm_answers({'allowed': False, 'reason': self.REASON})

        with self.assertRaisesMessage(ValidationError, self.REASON):
            ERPSignatoryApproval.override_approve(self.snapshot, self.first)

    @mock.patch('hrm_bridge.utils.notify_hrm')
    def test_an_allowed_approval_goes_through(self, _notify):
        self._hrm_answers({'allowed': True, 'reason': ''})

        self.approval.approve(self.first)
        self.approval.refresh_from_db()
        self.assertEqual(self.approval.status, 'Approved')

    @mock.patch('hrm_bridge.utils.notify_hrm')
    def test_an_unreachable_hrm_does_not_block_approval(self, _notify):
        self.client_class.return_value.post.return_value = None

        self.approval.approve(self.first)
        self.approval.refresh_from_db()
        self.assertEqual(self.approval.status, 'Approved')


class NotifyHRMRetryTests(TestCase):

    def setUp(self):
        sleep = mock.patch('hrm_bridge.utils.time.sleep')
        sleep.start()
        self.addCleanup(sleep.stop)

    # TestCase runs every test inside a transaction, where notify_hrm defers to
    # on_commit; the retry loop itself is exercised directly.
    PAYLOAD = {'task_type': 'employee_loan', 'hrm_object_id': '7', 'event': 'approved'}

    @mock.patch('hrm_bridge.utils.HRMServiceClient')
    def test_a_dropped_callback_is_retried(self, client):
        client.return_value.post.side_effect = [None, None, object()]

        self.assertTrue(bridge._deliver_callback(dict(self.PAYLOAD)))
        self.assertEqual(client.return_value.post.call_count, 3)

    @mock.patch('hrm_bridge.utils.HRMServiceClient')
    def test_gives_up_after_the_last_attempt_without_raising(self, client):
        client.return_value.post.side_effect = [None, RuntimeError('boom'), None]

        self.assertFalse(bridge._deliver_callback(dict(self.PAYLOAD)))
        self.assertEqual(client.return_value.post.call_count, bridge.CALLBACK_ATTEMPTS)

    @mock.patch('hrm_bridge.utils.HRMServiceClient')
    def test_inside_a_transaction_the_callback_waits_for_commit(self, client):
        client.return_value.post.return_value = object()

        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            bridge.notify_hrm('employee_loan', '7', 'approved')
            client.return_value.post.assert_not_called()

        self.assertEqual(len(callbacks), 1)
        callbacks[0]()
        self.assertEqual(client.return_value.post.call_count, 1)


class BackfillCommandTests(HRMBridgeTestCase):

    def test_records_resolved_chains_only_with_apply(self):
        self._layer(1, self.first, 'Approved', acted_minutes_ago=1)
        in_progress = HRMTaskSnapshot.objects.create(
            task_type=self.task_type, hrm_object_id='8', company=self.company, status='pending',
        )
        ERPSignatoryApproval._make_approval_row(
            self.content_type, in_progress, None, 'signatory', 1, self.second,
        )

        call_command('backfill_hrm_snapshot_statuses', stdout=StringIO())
        self.assertEqual(self._status(), 'pending')

        call_command('backfill_hrm_snapshot_statuses', '--apply', stdout=StringIO())
        self.assertEqual(self._status(), 'approved')
        in_progress.refresh_from_db()
        self.assertEqual(in_progress.status, 'pending')


class SignatoryDetailsReadTests(HRMBridgeTestCase):
    """HRM reads a chain without an acting employee: its display pages, and reconcile."""

    def _get(self, **params):
        from rest_framework.permissions import AllowAny
        from rest_framework.test import APIRequestFactory

        from sync_consumer.hrm_signatory_views import HRMSignatoryDetailsView

        view = HRMSignatoryDetailsView.as_view(
            authentication_classes=[], permission_classes=[AllowAny],
        )
        query = {'task_type': 'employee_loan', 'hrm_object_id': '7'}
        query.update(params)
        return view(APIRequestFactory().get('/signatory-details/', query))

    def test_a_read_only_call_without_an_employee_reports_the_outcome(self):
        response = self._get(all_false='true')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['overall_status'], 'Pending')
        self.assertIsNone(response.data['final_actor'])
        self.assertEqual(response.data['snapshot_status'], 'pending')


class FinalSignatoriesReadTests(HRMBridgeTestCase):
    """HRM asks who signs last for a task type, to name them on an approval made without
    the chain (an emergency salary advance)."""

    def _get(self, **params):
        from rest_framework.permissions import AllowAny
        from rest_framework.test import APIRequestFactory

        from sync_consumer.hrm_signatory_views import HRMSignatoryFinalSignatoriesView

        view = HRMSignatoryFinalSignatoriesView.as_view(
            authentication_classes=[], permission_classes=[AllowAny],
        )
        query = {'task_type': 'employee_loan', 'company_id': 'HB01'}
        query.update(params)
        return view(APIRequestFactory().get('/final-signatories/', query))

    def _engine(self, **overrides):
        from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryLayer

        values = dict(company=self.company, task_content_type=self.content_type,
                      task_type=self.task_type, is_active=True)
        values.update(overrides)
        engine = ERPSignatoryEngine.objects.create(**values)
        first = ERPSignatoryLayer.objects.create(engine=engine, layer_number=1, name='Manager')
        first.signatories.add(self.first)
        last = ERPSignatoryLayer.objects.create(engine=engine, layer_number=2, name='Managing Director')
        last.signatories.add(self.second)
        return engine

    def test_returns_the_last_layers_signatories(self):
        self._engine()

        response = self._get()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['employee_ids'], ['HB-E2'])
        self.assertEqual(response.data['layer_name'], 'Managing Director')

    def test_no_engine_is_an_empty_answer(self):
        response = self._get()

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['employee_ids'], [])

    def test_an_inactive_engine_is_ignored(self):
        self._engine(is_active=False)

        self.assertEqual(self._get().data['employee_ids'], [])

    def test_an_unknown_company_is_an_empty_answer(self):
        self._engine()

        self.assertEqual(self._get(company_id='NOPE').data['employee_ids'], [])

    def test_task_type_and_company_are_required(self):
        self.assertEqual(self._get(company_id='').status_code, 400)
