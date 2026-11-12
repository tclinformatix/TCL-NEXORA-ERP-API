"""
Phase 6a: issues / returns / backflush (M-06), operation logs + absorption (M-07), receipts + QC (M-08).

Reference order (see ExecutionTestBase): 10 m3 at standard 65.22/m3; slurry by-product at 15/m3.
"""
from datetime import timedelta
from unittest.mock import patch

from django.core.exceptions import ValidationError

from inventory_management.stock_management.models import (
    InventoryStockLedger, StockMovementType, StockReservation, WarehouseStockBalance,
)
from inventory_management.stock_management.utils.stock_movement_service import StockMovementService
from production.execution.models import IssueKind, IssueStatus, LogStatus, QCState, ReceiptStatus
from production.execution.utils import issue_service, log_service, receipt_service
from production.production_order.models import OrderStatus, OutputRole
from production.production_order.utils import production_order_service as orders

from tests.production_management.base import RECEIPT_SUBMIT, ExecutionTestBase
from tests.sales_management.base import D, TODAY, APIMixin, voucher_lines


def on_hand(item, warehouse, status='AVAILABLE'):
    return sum((b.quantity for b in WarehouseStockBalance.objects.filter(
        item=item, warehouse=warehouse, stock_status=status)), D('0'))


class ExecutionHelpers:

    def issue(self, order, quantity, item=None, kind=IssueKind.ISSUE, **data):
        component = order.components.get(item=item or self.w.cement)
        issue = issue_service.save_issue(order, self.w.employee, {
            'kind': kind, 'lines': [{'component': component.pk, 'quantity': D(str(quantity))}], **data})
        return issue_service.post_issue(issue, self.w.employee)

    def log(self, order, sequence, **hours):
        log_date = hours.pop('log_date', None)
        return log_service.log_operation(order, self.w.employee, {
            'operation': order.operations.get(sequence=sequence).pk, 'log_date': log_date,
            **{k: D(str(v)) for k, v in hours.items()}})


class IssueTests(ExecutionHelpers, ExecutionTestBase):

    def test_issue_return_and_cancel(self):
        w = self.w
        order = self.released_order()
        with self.assertRaisesMessage(ValidationError, 'more than the 30.600 still required'):
            self.issue(order, 31)
        issue = self.issue(order, 31, allow_excess=True)
        self.assertTrue(issue.issue_no.startswith('SLS-PIS-'))
        self.assertEqual((issue.status, issue.total_value), (IssueStatus.POSTED, D('372')))
        lines = voucher_lines(issue.journal_entry)
        self.assertEqual(lines[w.wip.code], (D('372'), D('0')))
        self.assertEqual(lines[w.inventory.code], (D('0'), D('372')))
        self.assertEqual(on_hand(w.cement, w.plant), D('69'))
        cement = order.components.get(item=w.cement)
        self.assertEqual((cement.issued_quantity, cement.issued_value, cement.reserved_quantity),
                         (D('31'), D('372'), D('0')))
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.IN_PROGRESS)
        self.assertTrue(InventoryStockLedger.objects.filter(production_issue=issue,
                                                            journal_entry=issue.journal_entry).exists())

        with self.assertRaisesMessage(ValidationError, 'Only 31.000 of Cement is on the order to return'):
            self.issue(order, 40, kind=IssueKind.RETURN)
        returned = self.issue(order, 1, kind=IssueKind.RETURN)
        self.assertTrue(returned.issue_no.startswith('SLS-PRT-'))
        self.assertEqual(voucher_lines(returned.journal_entry)[w.wip.code], (D('0'), D('12')))
        cement.refresh_from_db()
        self.assertEqual((cement.issued_quantity, cement.issued_value, cement.reserved_quantity),
                         (D('30'), D('360'), D('0.600')))

        issue_service.cancel_issue(returned, w.employee, 'Counted wrong')
        cement.refresh_from_db()
        self.assertEqual((cement.issued_quantity, on_hand(w.cement, w.plant)), (D('31'), D('69')))
        issue_service.cancel_issue(issue, w.employee, 'Wrong order')
        cement.refresh_from_db()
        self.assertEqual((cement.issued_quantity, cement.issued_value), (D('0'), D('0')))
        self.assertEqual((on_hand(w.cement, w.plant), cement.reserved_quantity), (D('100'), D('30.600')))
        with self.assertRaisesMessage(ValidationError, 'already cancelled'):
            issue_service.cancel_issue(issue, w.employee, 'again')
        with self.assertRaisesMessage(ValidationError, 'is already cancelled'):
            issue_service.post_issue(issue, w.employee)

    def test_issue_validation(self):
        w = self.w
        order = self.released_order()
        with self.assertRaisesMessage(ValidationError, 'Add at least one line'):
            issue_service.save_issue(order, w.employee, {'lines': []})
        with self.assertRaisesMessage(ValidationError, 'choose a component'):
            issue_service.save_issue(order, w.employee, {'lines': [{'component': order.pk, 'quantity': 1}]})
        with self.assertRaisesMessage(ValidationError, 'quantity above zero'):
            self.issue(order, 0)
        with self.assertRaisesMessage(ValidationError, 'Unknown kind'):
            issue_service.save_issue(order, w.employee, {'kind': 'GIFT', 'lines': []})
        with self.assertRaisesMessage(ValidationError, 'Cannot be in the future'):
            self.issue(order, 1, issue_date=TODAY + timedelta(days=1))
        other = self.released_order()
        with self.assertRaisesMessage(ValidationError, 'is not a component of'):
            issue_service._check_lines(order, IssueKind.ISSUE, [
                {'component': other.components.first(), 'quantity': D('1')}], False)
        draft = issue_service.save_issue(order, w.employee, {'lines': [
            {'component': order.components.get(item=w.cement).pk, 'quantity': 2}]})
        issue_service.save_issue(order, w.employee, {'lines': [
            {'component': order.components.get(item=w.cement).pk, 'quantity': 3}]}, draft)
        self.assertEqual(draft.lines.get().quantity, D('3'))
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            issue_service.cancel_issue(draft, w.employee, '')
        issue_service.cancel_issue(draft, w.employee, 'not needed')
        with self.assertRaisesMessage(ValidationError, 'Only a draft'):
            issue_service.save_issue(order, w.employee, {'lines': []}, draft)
        with self.assertRaisesMessage(ValidationError, 'Cannot issue to'):
            self.issue(self.approved_order(), 1)


class AbsorptionTests(ExecutionHelpers, ExecutionTestBase):

    def test_per_hour_and_per_unit_absorption(self):
        w = self.w
        order = self.released_order()
        log = self.log(order, 10, labour_hours='1.2', machine_hours='1.0')
        self.assertEqual((log.labour_amount, log.machine_amount, log.overhead_amount), (D('120'), D('50'), D('30')))
        lines = voucher_lines(log.journal_entry)
        self.assertEqual(lines[w.wip.code], (D('200'), D('0')))
        self.assertEqual(lines[w.absorbed_labour.code], (D('0'), D('120')))
        self.assertEqual(lines[w.absorbed_overhead.code], (D('0'), D('30')))
        self.assertEqual({l.cost_center for l in log.journal_entry.lines.filter(credit__gt=0)}, {w.plant_cost_center})
        mixing = self.log(order, 20, output_quantity='10')
        self.assertEqual((mixing.rate_basis, mixing.overhead_amount, mixing.total_amount), ('PER_UNIT', D('20'), D('20')))
        batching = order.operations.get(sequence=10)
        self.assertEqual((batching.actual_labour_hours, batching.absorbed_total), (D('1.2'), D('200')))

        old = self.log(order, 10, labour_hours='1', log_date=TODAY - timedelta(days=20))
        self.assertEqual(old.labour_amount, D('80'))  # the rate in force on the log date
        log_service.cancel_log(log, w.employee, 'Double entry')
        batching.refresh_from_db()
        # What is left is the back-dated log: 1 h × (80 labour + 20 overhead).
        self.assertEqual((batching.actual_labour_hours, batching.absorbed_total), (D('1'), D('100')))
        with self.assertRaisesMessage(ValidationError, 'already cancelled'):
            log_service.cancel_log(log, w.employee, 'again')

    def test_log_validation(self):
        w = self.w
        order = self.released_order()
        with self.assertRaisesMessage(ValidationError, 'Choose an operation'):
            log_service.log_operation(order, w.employee, {'operation': order.pk})
        with self.assertRaisesMessage(ValidationError, 'Enter hours or output'):
            self.log(order, 10)
        with self.assertRaisesMessage(ValidationError, 'cannot be negative'):
            self.log(order, 10, labour_hours='-1')
        with self.assertRaisesMessage(ValidationError, 'has no rate on'):
            self.log(order, 10, labour_hours='1', log_date=TODAY - timedelta(days=90))
        with self.assertRaisesMessage(ValidationError, 'Cannot be in the future'):
            self.log(order, 10, labour_hours='1', log_date=TODAY + timedelta(days=1))
        log = self.log(order, 10, labour_hours='1')
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            log_service.cancel_log(log, w.employee, '')
        self.assertEqual(log.status, LogStatus.POSTED)


class ReceiptTests(ExecutionHelpers, ExecutionTestBase):

    def test_receipt_at_standard_with_backflush(self):
        w = self.w
        order = self.released_order()
        receipt = self.receive(order, [(w.concrete, 10), (w.slurry, 1)])
        self.assertEqual((receipt.status, receipt.total_value), (ReceiptStatus.POSTED, D('667.20')))
        lines = voucher_lines(receipt.journal_entry)
        self.assertEqual(lines[w.fg_inventory.code], (D('667.20'), D('0')))
        self.assertEqual(lines[w.wip.code], (D('0'), D('667.20')))
        main = receipt.lines.get(item=w.concrete)
        self.assertEqual((main.unit_value, main.total_value, main.qc_state), (D('65.22'), D('652.20'),
                                                                               QCState.NOT_REQUIRED))
        self.assertEqual(on_hand(w.concrete, w.plant), D('10'))
        backflush = receipt.backflush_issues.get()
        self.assertEqual((backflush.lines.get().item, backflush.total_value), (w.sand, D('100')))
        self.assertEqual(order.components.get(item=w.sand).issued_quantity, D('5'))
        order.refresh_from_db()
        self.assertEqual((order.received_quantity, order.status), (D('10'), OrderStatus.IN_PROGRESS))
        self.assertTrue(InventoryStockLedger.objects.filter(
            production_receipt=receipt, movement_type=StockMovementType.BYPRODUCT_RECEIPT).exists())
        with self.assertRaisesMessage(ValidationError, 'was backflushed by'):
            issue_service.cancel_issue(backflush, w.employee, 'no')

        # A draft receipt would be stranded (nothing can be received once completed): delete it first.
        draft = receipt_service.save_receipt(order, w.employee, {'lines': [
            {'output': order.outputs.get(item=w.concrete).pk, 'quantity': D('0.5')}]})
        with self.assertRaisesMessage(ValidationError, 'A draft or rejected receipt is still open'):
            orders.complete(order, w.employee)
        receipt_service.delete_draft(draft)
        order = orders.complete(order, w.employee)
        self.assertEqual(order.status, OrderStatus.COMPLETED)
        self.assertFalse(StockReservation.objects.filter(status='ACTIVE').exists())

    def test_partial_receipts_and_over_production_limit(self):
        w = self.w
        order = self.released_order()
        self.receive(order, [(w.concrete, 4)])
        self.assertEqual(order.components.get(item=w.sand).issued_quantity, D('2.000'))
        receipt_service.save_receipt(order, w.employee, {'lines': [
            {'output': order.outputs.get(item=w.concrete).pk, 'quantity': D('6')}]})
        with patch(RECEIPT_SUBMIT):
            receipt_service.submit_receipt(order.receipts.get(status=ReceiptStatus.DRAFT), w.employee)
        # 4 posted + 6 pending; the plant allows 10% over → 11.
        with self.assertRaisesMessage(ValidationError, 'over the limit of 11'):
            receipt_service.save_receipt(order, w.employee, {'lines': [
                {'output': order.outputs.get(item=w.concrete).pk, 'quantity': D('2')}]})
        # Round limits print as plain numbers (110, not 1.1E+2).
        big = self.released_order('100')
        with self.assertRaisesMessage(ValidationError, 'over the limit of 110 '):
            receipt_service.save_receipt(big, w.employee, {'lines': [
                {'output': big.outputs.get(item=w.concrete).pk, 'quantity': D('115')}]})
        with self.assertRaisesMessage(ValidationError, 'Draft or pending'):
            from production.costing.utils.production_cost_service import close
            order.status = OrderStatus.COMPLETED
            order.save()
            close(order, w.employee)

    def test_scrap_line_and_receipt_validation(self):
        w = self.w
        order = self.released_order()
        receipt = self.receive(order, [(w.concrete, 10),
                                       {'role': OutputRole.SCRAP, 'item': w.fines.pk, 'unit_value': '3',
                                        'quantity': '2'}])
        scrap = receipt.lines.get(item=w.fines)
        self.assertEqual((scrap.output.role, scrap.total_value), (OutputRole.SCRAP, D('6')))
        self.assertTrue(InventoryStockLedger.objects.filter(production_receipt_line=scrap,
                                                            movement_type=StockMovementType.SCRAP_RECEIPT).exists())
        for lines, message in (
            ([], 'at least one output'),
            ([{'output': order.pk, 'quantity': 1}], 'not on'),
            ([{'quantity': 1}], 'or receive the item as scrap'),
            ([{'role': 'SCRAP', 'quantity': 1}], 'choose the scrap item'),
            ([{'role': 'SCRAP', 'item': w.fines.pk, 'unit_value': '-1', 'quantity': 1}], 'cannot be negative'),
            ([{'role': 'SCRAP', 'item': w.slurry.pk, 'quantity': 1}], 'already an output'),
            ([{'output': order.outputs.get(item=w.slurry).pk, 'quantity': 0}], 'quantity above zero'),
            ([{'output': order.outputs.get(item=w.slurry).pk, 'quantity': 1},
              {'output': order.outputs.get(item=w.slurry).pk, 'quantity': 1}], 'listed twice'),
        ):
            with self.subTest(message=message), self.assertRaisesMessage(ValidationError, message):
                receipt_service.save_receipt(order, w.employee, {'lines': lines})
        with self.assertRaisesMessage(ValidationError, 'Cannot be in the future'):
            receipt_service.save_receipt(order, w.employee, {'receipt_date': TODAY + timedelta(days=1), 'lines': [
                {'output': order.outputs.get(item=w.slurry).pk, 'quantity': 1}]})

    def test_qc_release_and_reject(self):
        w = self.w
        order = self.released_order()
        first = self.receive(order, [(w.concrete, 5)], qc_required=True)
        self.assertEqual(first.lines.get().qc_state, QCState.PENDING)
        self.assertEqual((on_hand(w.concrete, w.plant, 'QUARANTINE'), on_hand(w.concrete, w.plant)), (D('5'), D('0')))
        receipt_service.qc_release(first, w.employee)
        self.assertEqual((on_hand(w.concrete, w.plant, 'QUARANTINE'), on_hand(w.concrete, w.plant)), (D('0'), D('5')))
        with self.assertRaisesMessage(ValidationError, 'Nothing on this receipt is awaiting QC'):
            receipt_service.qc_release(first, w.employee)

        second = self.receive(order, [(w.concrete, 2)], qc_required=True)
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            receipt_service.qc_reject(second, w.employee, '')
        receipt_service.qc_reject(second, w.employee, 'Slump test failed')
        self.assertEqual(second.lines.get().qc_state, QCState.REJECTED)
        self.assertEqual(on_hand(w.concrete, w.plant, 'QUARANTINE'), D('0'))
        from accounting.models import JournalEntry
        entry = JournalEntry.objects.filter(system_source='PRODUCTION_RECEIPT', narration__contains='QC rejected').get()
        self.assertEqual(voucher_lines(entry)[w.scrap_loss.code], (D('130.44'), D('0')))
        with self.assertRaisesMessage(ValidationError, 'rejected by QC'):
            receipt_service.cancel_receipt(second, w.employee, 'undo')

    def test_cancel_posted_receipt(self):
        w = self.w
        order = self.released_order()
        receipt = self.receive(order, [(w.concrete, 10), (w.slurry, 1)])
        receipt_service.cancel_receipt(receipt, w.employee, 'Wrong order')
        receipt.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((receipt.status, order.received_quantity), (ReceiptStatus.CANCELLED, D('0')))
        self.assertEqual((on_hand(w.concrete, w.plant), on_hand(w.sand, w.plant)), (D('0'), D('50')))
        self.assertEqual(receipt.backflush_issues.get().status, IssueStatus.CANCELLED)
        self.assertEqual(order.outputs.get(item=w.slurry).received_quantity, D('0'))

        again = self.receive(order, [(w.concrete, 3)])
        StockMovementService().apply_out(company=w.company, item=w.concrete, warehouse=w.plant,
                                         movement_type=StockMovementType.SALES_ISSUE, date=TODAY, quantity=D('2'))
        with self.assertRaisesMessage(ValidationError, 'no longer all in stock'):
            receipt_service.cancel_receipt(again, w.employee, 'too late')
        with self.assertRaisesMessage(ValidationError, 'Give a reason'):
            receipt_service.cancel_receipt(again, w.employee, '')

    def test_rejection_and_draft_handling(self):
        w = self.w
        order = self.released_order()
        output = order.outputs.get(item=w.concrete).pk
        receipt = receipt_service.save_receipt(order, w.employee, {'lines': [
            {'role': 'SCRAP', 'item': w.fines.pk, 'unit_value': '1', 'quantity': 1}]})
        receipt_service.delete_draft(receipt)
        self.assertFalse(order.outputs.filter(item=w.fines).exists())
        receipt = receipt_service.save_receipt(order, w.employee, {'lines': [{'output': output, 'quantity': 3}]})
        with patch(RECEIPT_SUBMIT):
            receipt_service.submit_receipt(receipt, w.employee)
        with self.assertRaisesMessage(ValidationError, 'cannot be changed'):
            receipt_service.save_receipt(order, w.employee, {'lines': [{'output': output, 'quantity': 3}]}, receipt)
        with patch('production.execution.utils.receipt_service.rejection_of', return_value=(w.approver, 'Count')):
            receipt_service.ReceiptApprovalHandler.post_rejection_logic(receipt.pk)
        receipt.refresh_from_db()
        self.assertEqual(receipt_service.ReceiptApprovalHandler.get_main_status(receipt.pk), 'rejected')
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            receipt_service.ReceiptApprovalHandler.post_rejection_logic(receipt.pk)
        with self.assertRaisesMessage(ValidationError, 'not pending approval'):
            receipt_service.post_receipt(receipt, w.employee)
        receipt_service.cancel_receipt(receipt, w.employee, 'Not needed')
        with self.assertRaisesMessage(ValidationError, 'cannot be cancelled'):
            receipt_service.cancel_receipt(receipt, w.employee, 'again')
        with self.assertRaisesMessage(ValidationError, 'Only a draft'):
            receipt_service.delete_draft(receipt)


class ExecutionAPITests(APIMixin, ExecutionHelpers, ExecutionTestBase):

    def test_issue_log_receipt_through_the_api(self):
        w = self.w
        order = self.released_order()
        cement = order.components.get(item=w.cement)
        # A post refused for stock leaves no draft behind.
        self.assertContains(self.client.post('/api/production/production-issues/create/', {
            'order': str(order.pk), 'post': True, 'allow_excess': True,
            'lines': [{'component': str(cement.pk), 'quantity': '500'}]}, format='json'), 'stock', status_code=400)
        self.assertFalse(order.issues.exists())
        response = self.client.post('/api/production/production-issues/create/', {
            'order': str(order.pk), 'warehouse': str(w.plant.pk), 'issue_date': str(TODAY), 'post': True,
            'lines': [{'component': str(cement.pk), 'quantity': '30.6'}]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['data']['status'], 'POSTED')
        draft = self.client.post('/api/production/production-issues/create/', {
            'order': str(order.pk), 'kind': 'RETURN', 'lines': [{'component': str(cement.pk), 'quantity': '1'}]},
            format='json').json()['data']
        self.assertEqual(self.client.put(f'/api/production/production-issues/{draft["id"]}/update/', {
            'lines': [{'component': str(cement.pk), 'quantity': '0.6'}]}, format='json').status_code, 200)
        self.assertEqual(self.client.post(f'/api/production/production-issues/{draft["id"]}/post/')
                         .json()['data']['total_value'], '7.200000')
        self.assertEqual(self.client.post(f'/api/production/production-issues/{draft["id"]}/cancel/',
                                          {'reason': 'x'}, format='json').status_code, 200)
        other = self.client.post('/api/production/production-issues/create/', {
            'order': str(order.pk), 'allow_excess': True,
            'lines': [{'component': str(cement.pk), 'quantity': '0.1'}]},
            format='json').json()['data']
        self.assertEqual(self.client.delete(f'/api/production/production-issues/{other["id"]}/delete/')
                         .status_code, 200)
        self.assertContains(self.client.post('/api/production/production-issues/create/', {
            'order': str(order.pk), 'warehouse': str(order.pk), 'lines': []}, format='json'),
            'Not found in this company', status_code=400)
        self.assertEqual(len(self.client.get('/api/production/production-issues/fetch/',
                                             {'order': str(order.pk), 'kind': 'ISSUE'}).json()['results']), 1)

        response = self.client.post('/api/production/operation-logs/create/', {
            'order': str(order.pk), 'operation': str(order.operations.get(sequence=10).pk), 'labour_hours': '1',
            'log_date': str(TODAY)}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        log_id = response.json()['data']['id']
        self.assertEqual(self.client.post(f'/api/production/operation-logs/{log_id}/cancel/', {'reason': 'x'},
                                          format='json').json()['data']['status'], 'CANCELLED')
        self.assertEqual(len(self.client.get('/api/production/operation-logs/fetch/',
                                             {'order': str(order.pk)}).json()['results']), 1)

        response = self.client.post('/api/production/production-receipts/create/', {
            'order': str(order.pk), 'receipt_date': str(TODAY), 'lines': [
                {'output': str(order.outputs.get(item=w.concrete).pk), 'quantity': '10'}]}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        rid = response.json()['data']['id']
        self.assertEqual(self.client.put(f'/api/production/production-receipts/{rid}/update/', {
            'qc_required': True, 'lines': [{'output': str(order.outputs.get(item=w.concrete).pk),
                                            'quantity': '9'}]}, format='json').status_code, 200)
        with patch(RECEIPT_SUBMIT):
            self.assertEqual(self.client.post(f'/api/production/production-receipts/{rid}/submit-approval/')
                             .json()['data']['status'], 'PENDING_APPROVAL')
        with patch('production.execution.utils.receipt_service.final_approver', return_value=w.approver):
            receipt_service.ReceiptApprovalHandler.post_approval_logic(rid)
        self.assertEqual(self.client.post(f'/api/production/production-receipts/{rid}/qc-release/')
                         .json()['data']['lines'][0]['qc_state'], 'RELEASED')
        self.assertContains(self.client.post(f'/api/production/production-receipts/{rid}/qc-reject/',
                                             {'reason': 'x'}, format='json'), 'awaiting QC', status_code=400)
        self.assertContains(self.client.delete(f'/api/production/production-receipts/{rid}/delete/'),
                            'Only a draft', status_code=400)
        self.assertEqual(self.client.post(f'/api/production/production-receipts/{rid}/cancel/', {'reason': 'x'},
                                          format='json').json()['data']['status'], 'CANCELLED')
        self.assertEqual(len(self.client.get('/api/production/production-receipts/fetch/',
                                             {'status': 'CANCELLED', 'search': order.order_no})
                             .json()['results']), 1)
        self.assertContains(self.client.get('/api/production/production-receipts/fetch/', {'status': 'X'}),
                            'Unknown status', status_code=400)
        for base, pk in (('production-issues', draft['id']), ('operation-logs', log_id),
                         ('production-receipts', rid)):
            self.assertEqual(self.client.get(f'/api/production/{base}/{pk}/get-history/').status_code, 200)
            self.assertEqual(self.client.get(f'/api/production/{base}/get-model-history/').status_code, 200)
        self.assertEqual(self.client.get(f'/api/production/production-issues/{draft["id"]}/detail/').status_code, 200)
        self.assertEqual(self.client.get(f'/api/production/production-receipts/{rid}/detail/').status_code, 200)
        self.assertEqual(self.client.get('/api/production/production-receipts/'
                                         '00000000-0000-0000-0000-000000000000/detail/').status_code, 404)
