"""
An approval chain must never be routed to someone who has left — and a refusal must
leave nothing behind.

A payroll run was finalized against a chain that silently skipped its last two layers,
including the Managing Director's non-overridable one. Three faults combined to do it:

* ``create_approvals_for_task`` refused a layer whose signatory had resigned, but the
  view caught that refusal *inside* its ``@transaction.atomic`` block and returned a
  Response, so nothing propagated out of the atomic function and Django committed the
  half-built chain anyway;
* the next submission therefore found "approvals already exist" and took the reset path,
  and ``reset_all_approvals`` clones the rows it finds rather than reading the engine, so
  the missing layers stayed missing;
* ``get_task_status`` judges completion against the rows that exist, so the truncated
  chain reported Approved once the surviving layers had signed.

These pin the two halves of the fix — the refusal itself, and the rollback that makes a
refusal leave no trace — plus the wording that tells the reader what to change.
"""

from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TestCase

from hrm_bridge.models import HRMTaskSnapshot, HRMTaskType
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from sync_consumer.hrm_signatory_views import HRMSignatoryBaseView
from system_manager.signatory_layer.models import (
    ERPSignatoryApproval,
    ERPSignatoryEngine,
    ERPSignatoryLayer,
)


class InactiveApproverBase(TestCase):
    """A two-layer engine over one HRM task, so a middle layer can be made to fail."""

    def setUp(self):
        self.company = CompanyModelSnapShot.objects.create(
            reference_id='IA01', reference_source='hrm', company_name='Inactive Co',
            company_short_name='IAC',
        )
        self.first = self._employee('IA-E1', 'First Approver')
        self.second = self._employee('IA-E2', 'Second Approver')

        self.task_type = HRMTaskType.objects.create(key='payroll_run', label='Payroll Run')
        self.snapshot = HRMTaskSnapshot.objects.create(
            task_type=self.task_type, hrm_object_id='301', company=self.company,
            status='pending', payload={},
        )
        self.content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)
        self.engine = ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=self.content_type,
            task_type=self.task_type,
        )
        self._layer(1, self.first)
        self._layer(2, self.second)

    def _employee(self, employee_id, name, status='Active'):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name, employee_status=status,
            company_reference_id='IA01', company_name='Inactive Co',
        )

    def _layer(self, number, *signatories):
        layer = ERPSignatoryLayer.objects.create(
            engine=self.engine, layer_number=number, name=f'Layer {number}',
        )
        layer.signatories.set(signatories)
        return layer

    def _resign(self, employee):
        employee.employee_status = 'Resigned'
        employee.save(update_fields=['employee_status'])

    def _rows(self):
        return ERPSignatoryApproval._base_manager.filter(
            task_content_type=self.content_type, task_object_id=str(self.snapshot.pk),
        )

    def _create_chain(self):
        with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            return ERPSignatoryApproval.create_approvals_for_task(
                self.snapshot, self.engine, {},
            )


class RefusesAnApproverWhoHasLeftTests(InactiveApproverBase):

    def test_building_a_chain_refuses_the_resigned_layer(self):
        self._resign(self.second)

        with self.assertRaises(ValidationError) as ctx:
            self._create_chain()

        message = str(ctx.exception)
        self.assertIn('IA-E2', message)
        self.assertIn('signatory layer 2', message, 'must name which layer to fix')
        self.assertIn('Resigned', message, "must state the approver's actual status")
        self.assertIn('not Active', message)

    def test_the_message_says_nothing_was_submitted_and_what_to_change(self):
        self._resign(self.second)

        with self.assertRaises(ValidationError) as ctx:
            self._create_chain()

        message = str(ctx.exception)
        self.assertIn('Nothing was submitted', message)
        self.assertIn('signatory configuration', message)

    def test_an_all_active_chain_still_builds(self):
        self._create_chain()

        self.assertEqual(self._rows().count(), 2)


class ResubmissionRefusesTheSameTests(InactiveApproverBase):
    """The reset path clones approvers, so it has to apply the same rule."""

    def test_resetting_refuses_once_an_approver_has_left(self):
        self._create_chain()
        self._resign(self.second)

        with self.assertRaises(ValidationError) as ctx:
            with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
                ERPSignatoryApproval.reset_all_approvals(self.snapshot)

        self.assertIn('IA-E2', str(ctx.exception))

    def test_resetting_an_all_active_chain_opens_a_new_round(self):
        self._create_chain()

        with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            ok, _ = ERPSignatoryApproval.reset_all_approvals(self.snapshot)

        self.assertTrue(ok)
        self.assertEqual(self._rows().filter(submission_round=2).count(), 2)


class ARefusalLeavesNothingBehindTests(InactiveApproverBase):
    """The half-built chain that started all this.

    The write handlers catch their own exceptions inside ``@transaction.atomic`` and turn
    them into an error Response. Nothing then propagates out of the atomic function, so
    without an explicit rollback Django commits whatever the failed call already wrote.
    """

    def test_reporting_an_error_marks_the_transaction_for_rollback(self):
        with transaction.atomic():
            ERPSignatoryApproval._make_approval_row(
                self.content_type, self.snapshot, None, 'signatory', 1, self.first,
            )
            self.assertTrue(self._rows().exists(), 'row written before the failure')

            HRMSignatoryBaseView()._error(ValidationError('refused'))

            self.assertTrue(
                transaction.get_connection().needs_rollback,
                'reporting the error must mark the transaction for rollback',
            )

        self.assertFalse(
            self._rows().exists(),
            'a refused call must not leave a partial approval chain behind',
        )
