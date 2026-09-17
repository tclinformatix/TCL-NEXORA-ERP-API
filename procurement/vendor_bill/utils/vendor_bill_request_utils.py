"""
Vendor Bill Request Utils
=========================
Request-scoped read + lifecycle utility for VendorBill, mirroring the
DebitNote / GRN utils. Wraps VendorBillService with HTTP responses.
"""

import logging

from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from snapshot.models import EmployeeModelSnapshot
from system_manager.error_flattener import flatten_error

from procurement.vendor_bill.models import VendorBill, BillStatus
from procurement.vendor_bill.utils.vendor_bill_service import VendorBillService
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
logger = logging.getLogger(__name__)


class VendorBillRequestUtils:

    def __init__(self, request):
        self.request = request
        self._service = VendorBillService()
        self.user_companies = self.user_access_service_utils.get_user_company()[1]
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_employee(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    # ── Reads ──────────────────────────────────────────────────────────────────

    def fetch_bills(self, params):
        qs = VendorBill.objects.select_related(
            'supplier', 'purchase_order', 'currency', 'journal_entry',
        ).order_by('-created_at').filter(company__in=self.user_companies)
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('match_status'):
            qs = qs.filter(match_status=params['match_status'])
        if params.get('supplier'):
            qs = qs.filter(supplier_id=params['supplier'])
        if params.get('purchase_order'):
            qs = qs.filter(purchase_order_id=params['purchase_order'])
        if params.get('date_from'):
            qs = qs.filter(supplier_invoice_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(supplier_invoice_date__lte=params['date_to'])
        return qs

    def get_detail(self, pk):
        try:
            return VendorBill.objects.select_related(
                'supplier', 'purchase_order', 'currency', 'company',
                'journal_entry', 'ap_account', 'clearing_account',
            ).prefetch_related('line_items__item', 'payable_records').get(pk=pk), None
        except VendorBill.DoesNotExist:
            return None, 'Vendor Bill not found.'

    def billable_grns(self, params):
        rows = VendorBillService.list_billable_grn_lines(
            supplier_id=params.get('supplier'),
            purchase_order_id=params.get('purchase_order'),
        )
        from procurement.purchase_order.utils.po_costing import bill_line_expected, po_cost_plan

        plans = {}
        data = []
        for line, available in rows:
            grn = line.grn
            po = grn.purchase_order
            if po.pk not in plans:
                plans[po.pk] = po_cost_plan(po)
            # What billing all of the available quantity should carry from the PO; the form
            # prorates it as the user edits the quantity, and the server recomputes on save.
            expected = bill_line_expected(line, available, plan=plans[po.pk])
            data.append({
                'grn_line': str(line.pk),
                'grn': str(grn.pk),
                'grn_no': grn.grn_no,
                'purchase_order': str(grn.purchase_order_id),
                'po_no': grn.purchase_order.po_no,
                'po_line': str(line.po_line_item_id),
                'item': str(line.po_line_item.item_id),
                'item_name': getattr(line.po_line_item.item, 'name', None),
                'po_unit_price': str(line.po_line_item.unit_price),
                'received_quantity': str(line.received_quantity),
                'available_to_bill': str(available),
                'po_discount_amount': str(line.po_line_item.discount_amount),
                'expected_discount': f"{expected['discount']:.3f}",
                'expected_adjustments': [
                    {'po_adjustment': a['id'], 'name': a['name'], 'direction': a['direction'],
                     'in_item_cost': a['in_item_cost'], 'amount': f"{a['amount']:.3f}"}
                    for a in expected['adjustments']
                ],
                'stock_unit_cost': str(line.stock_unit_cost) if line.cost_basis else None,
                'vat_percentage': str(line.po_line_item.value_added_tax_percentage),
                'ait_percentage': str(line.po_line_item.advance_income_tax_percentage),
            })
        return data

    def billable_landed_grns(self, params):
        rows = VendorBillService.list_billable_landed_grns(
            supplier_id=params.get('supplier'),
            purchase_order_id=params.get('purchase_order'),
        )
        data = []
        for grn, remaining in rows:
            payable = grn.purchase_payable
            data.append({
                'grn': str(grn.pk),
                'grn_no': grn.grn_no,
                'purchase_order': str(grn.purchase_order_id),
                'po_no': grn.purchase_order.po_no,
                'goods_supplier': str(grn.purchase_order.supplier_id),
                'landed_cost_amount': str(payable.landed_cost_amount),
                'billed_landed_amount': str(payable.billed_landed_amount),
                'remaining_landed': str(remaining),
                'grn_line_ids': [str(l.pk) for l in grn.line_items.all()],
            })
        return data

    # ── Lifecycle ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_bill(self, payload):
        employee = self._get_employee()
        try:
            bill = self._service.create_bill(payload, employee)
            self._service._log(bill, 'BILL_CREATED', employee,
                               f'Vendor Bill {bill.bill_no} created.')
            return bill, None
        except ValidationError as e:
            return None, flatten_error(e)
        except Exception as e:
            logger.error('vendor bill create failed: %s', e, exc_info=True)
            return None, flatten_error(e)

    @transaction.atomic
    def update_bill(self, bill, payload):
        employee = self._get_employee()
        try:
            updated = self._service.update_bill(bill, payload, employee)
            return updated, None
        except ValidationError as e:
            return None, flatten_error(e)
        except Exception as e:
            logger.error('vendor bill update failed: %s', e, exc_info=True)
            return None, flatten_error(e)

    def match(self, bill):
        try:
            company = bill.company
            stats = self._service._match_service(company).evaluate(bill, persist=False)
            return Response({'data': stats})
        except Exception as e:
            logger.error('vendor bill match failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def submit_for_approval(self, bill):
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(bill, employee)
            self._service._log(bill, 'BILL_SUBMITTED', employee,
                               f'Vendor Bill {bill.bill_no} submitted for approval.')
            return Response({'message': f'Vendor Bill {bill.bill_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('vendor bill submit failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, bill, payload):
        rejectable = {BillStatus.DRAFT, BillStatus.PENDING_APPROVAL}
        if bill.status not in rejectable:
            return Response({
                'error': f'Vendor Bill cannot be rejected from status: {bill.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        VendorBill.objects.filter(pk=bill.pk).update(
            status=BillStatus.REJECTED,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        self._service._log(bill, 'BILL_REJECTED', employee,
                           f'Vendor Bill {bill.bill_no} rejected: {reason}')
        return Response({'message': f'Vendor Bill {bill.bill_no} rejected.'})

    @transaction.atomic
    def reverse(self, bill, payload):
        employee = self._get_employee()
        reason = (payload.get('reason') or payload.get('rejection_reason') or '').strip()
        try:
            self._service.reverse(bill, employee, reason)
            return Response({'message': f'Vendor Bill {bill.bill_no} reversed.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('vendor bill reverse failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
