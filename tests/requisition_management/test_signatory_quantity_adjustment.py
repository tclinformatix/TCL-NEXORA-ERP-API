"""
Signatories lowering line quantities while a requisition awaits approval.
"""
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from requisition_management.models import Requisition, RequisitionLineQuantityAdjustment
from requisition_management.serializers.requisition_serializers import RequisitionDetailSerializer
from requisition_management.utils.quantity_adjustment import RequisitionQuantityAdjustmentService
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import (
    ERPSignatoryApproval, ERPSignatoryEngine, ERPSignatoryLayer,
)
from tests.requisition_management.test_item_type_invariant import ItemTypeInvariantBase

D = Decimal


class SignatoryQuantityAdjustmentTests(ItemTypeInvariantBase):

    def setUp(self):
        self.first = self._signatory('SQA-E1', 'First Signatory')
        self.last = self._signatory('SQA-E2', 'Last Signatory')
        self.outsider = self._signatory('SQA-E3', 'Not A Signatory')
        engine = ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=ContentType.objects.get_for_model(Requisition),
        )
        for number, employee in ((1, self.first), (2, self.last)):
            layer = ERPSignatoryLayer.objects.create(engine=engine, layer_number=number, name=f'L{number}')
            layer.signatories.set([employee])

        self.requisition = self._make_requisition(status='SUBMITTED', no='SQA-REQ-1')
        self.line = self._new_line(self.requisition, requisition_quantity=D('10.000'), unit_price=D('5.000'))
        self.line.save()
        with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            ERPSignatoryApproval.create_approvals_for_task(self.requisition, engine, {})

    def _signatory(self, employee_id, name):
        return EmployeeModelSnapshot.objects.create(
            employee_id=employee_id, employee_full_name=name, employee_status='Active',
            company_reference_id='77', company_name='Invariant Co',
        )

    def as_(self, employee):
        request = SimpleNamespace(user=SimpleNamespace(employee_id=employee.employee_id, is_superuser=False), META={})
        return RequisitionQuantityAdjustmentService(request)

    def adjust(self, employee, quantity, reason='Only six fit the site store'):
        return self.as_(employee).adjust(
            self.requisition, [{'line_id': str(self.line.pk), 'quantity': quantity}], reason)

    def test_the_pending_signatory_lowers_a_quantity(self):
        self.assertTrue(self.as_(self.first).can_adjust(self.requisition)[0])
        adjustments, _ = self.adjust(self.first, '6')

        self.line.refresh_from_db()
        self.requisition.refresh_from_db()
        self.assertEqual((self.line.requisition_quantity, self.line.requested_quantity), (D('6.000'), D('10.000')))
        self.assertEqual(self.line.line_total, D('30.000'))
        self.assertEqual(self.requisition.total_amount, D('30.000'))
        [row] = adjustments
        self.assertEqual((row.previous_quantity, row.new_quantity, row.requested_quantity), (D('10'), D('6'), D('10')))
        self.assertEqual((row.adjusted_by, row.reason), (self.first, 'Only six fit the site store'))

    def test_a_later_adjustment_is_capped_by_the_request_not_the_last_figure(self):
        self.adjust(self.first, '6')
        self.adjust(self.last, '8')           # back up, still within the 10 requested
        with self.assertRaisesMessage(ValidationError, 'more than the 10 requested'):
            self.adjust(self.last, '11')
        self.line.refresh_from_db()
        self.assertEqual(self.line.requisition_quantity, D('8.000'))
        self.assertEqual(RequisitionLineQuantityAdjustment.objects.filter(line_item=self.line).count(), 2)

    def test_who_may_adjust(self):
        self.assertFalse(self.as_(self.outsider).can_adjust(self.requisition)[0])
        with self.assertRaisesMessage(ValidationError, 'signatory whose approval is pending'):
            self.adjust(self.outsider, '5')
        # The last layer may act (and override) at any point, as for vouchers and budgets.
        self.assertTrue(self.as_(self.last).can_adjust(self.requisition)[0])

    def test_only_while_awaiting_approval(self):
        for status in ('DRAFT', 'APPROVED', 'REJECTED'):
            Requisition.objects.filter(pk=self.requisition.pk).update(requisition_status=status)
            self.requisition.refresh_from_db()
            with self.assertRaisesMessage(ValidationError, 'awaits approval'):
                self.adjust(self.first, '5')

    def test_guards(self):
        with self.assertRaisesMessage(ValidationError, 'reason'):
            self.adjust(self.first, '5', reason='  ')
        with self.assertRaisesMessage(ValidationError, 'greater than zero'):
            self.adjust(self.first, '0')
        with self.assertRaisesMessage(ValidationError, 'No quantity was changed'):
            self.adjust(self.first, '10')
        with self.assertRaisesMessage(ValidationError, 'not a line of this requisition'):
            self.as_(self.first).adjust(self.requisition, [{'line_id': 'nope', 'quantity': '1'}], 'x')
        self.line.refresh_from_db()
        self.assertIsNone(self.line.requested_quantity)

    def test_the_details_page_learns_who_can_adjust(self):
        request = SimpleNamespace(user=SimpleNamespace(
            employee_id=self.first.employee_id, is_superuser=False), META={})
        serializer = RequisitionDetailSerializer(self.requisition, context={'request': request})
        self.assertTrue(serializer.get_can_adjust_quantities(self.requisition))
        request.user.employee_id = self.outsider.employee_id
        self.assertFalse(serializer.get_can_adjust_quantities(self.requisition))

    def test_history_endpoint_only_serves_visible_requisitions(self):
        from rest_framework.test import APIRequestFactory, force_authenticate
        from requisition_management.utils.requisition_utils import RequisitionUtils
        from requisition_management.views.requisition_views import RequisitionViewSet

        self.adjust(self.first, '6')
        view = RequisitionViewSet.as_view({'get': 'quantity_adjustments'})
        user = SimpleNamespace(is_authenticated=True, username='sqa', employee_id=self.first.employee_id,
                               is_superuser=False)

        def get(visible_qs):
            request = APIRequestFactory().get('/')
            force_authenticate(request, user=user)
            access = 'system_manager.utils.user_access_service_utils.UserAccessServiceUtils'
            with mock.patch('permission_manager.client.HRMPermissionClient.check_user_permission',
                            return_value=True), \
                 mock.patch(f'{access}.get_user_company', return_value=(self.company, [self.company])), \
                 mock.patch(f'{access}.get_user_location', return_value=(None, [])), \
                 mock.patch.object(RequisitionUtils, '_get_base_queryset', return_value=visible_qs):
                return view(request, pk=str(self.requisition.pk))

        response = get(Requisition.objects.all())
        self.assertEqual(response.status_code, 200)
        [row] = response.data
        self.assertEqual((row['previous_quantity'], row['new_quantity']), ('10.000', '6.000'))

        # Another company's / location's requisition: not found, history not leaked.
        response = get(Requisition.objects.none())
        self.assertEqual(response.status_code, 404)


class OverrideLayerQuantityAdjustmentTests(ItemTypeInvariantBase):
    """A can_override layer reaches the pending layers below it, before its own turn."""

    def setUp(self):
        self.l1 = self._signatory('OVR-E1', 'Layer One')
        self.mid = self._signatory('OVR-E2', 'Override Layer')
        self.plain_mid = self._signatory('OVR-E4', 'Plain Layer')
        self.top = self._signatory('OVR-E3', 'Final Layer')
        self.engine = ERPSignatoryEngine.objects.create(
            company=self.company, task_content_type=ContentType.objects.get_for_model(Requisition),
            allow_roles_to_override=True,
        )
        for number, employee, override in ((1, self.l1, False), (2, self.plain_mid, False),
                                           (3, self.mid, True), (4, self.top, False)):
            layer = ERPSignatoryLayer.objects.create(
                engine=self.engine, layer_number=number, name=f'L{number}', can_override=override)
            layer.signatories.set([employee])
        self.requisition = self._make_requisition(status='SUBMITTED', no='OVR-REQ-1')
        self.line = self._new_line(self.requisition, requisition_quantity=D('10.000'), unit_price=D('5.000'))
        self.line.save()
        with mock.patch.object(ERPSignatoryApproval, 'notify_current_layer'):
            ERPSignatoryApproval.create_approvals_for_task(self.requisition, self.engine, {})

    _signatory = SignatoryQuantityAdjustmentTests._signatory
    as_ = SignatoryQuantityAdjustmentTests.as_

    def test_override_layer_adjusts_before_its_turn(self):
        self.assertTrue(self.as_(self.mid).can_adjust(self.requisition)[0])
        self.as_(self.mid).adjust(
            self.requisition, [{'line_id': str(self.line.pk), 'quantity': '7'}], 'Trimmed at review')
        self.line.refresh_from_db()
        self.assertEqual(self.line.requisition_quantity, D('7.000'))

    def test_plain_layer_waits_for_its_turn(self):
        self.assertFalse(self.as_(self.plain_mid).can_adjust(self.requisition)[0])

    def test_override_needs_the_engine_switch(self):
        self.engine.allow_roles_to_override = False
        self.engine.save(update_fields=['allow_roles_to_override'])
        self.assertFalse(self.as_(self.mid).can_adjust(self.requisition)[0])

    def test_no_reach_once_everything_below_is_decided(self):
        content_type = ContentType.objects.get_for_model(Requisition)
        ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(self.requisition.pk), sequence__lt=3,
        ).update(status='Approved')
        # Layer 3 is now simply the pending layer: allowed through the normal path.
        self.assertTrue(self.as_(self.mid).can_adjust(self.requisition)[0])
        self.assertFalse(self.as_(self.l1).can_adjust(self.requisition)[0])
