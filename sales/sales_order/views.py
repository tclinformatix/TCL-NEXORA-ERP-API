"""
SALES ORDERS API — mounted at /api/sales/sales-orders/   (feature 'sales-orders')

  GET  fetch/                ?company ?search ?status ?order_type ?customer ?salesperson ?project ?date_from ?date_to
  GET  lookups/              ?company        types, statuses, warehouses, credit modes, override flags
  GET  {id}/detail/
  GET  {id}/availability/    per line: open, reserved, available-to-promise, shortage
  GET  {id}/credit/          the customer's exposure as this order would add to it
  GET  {id}/proforma/        proforma invoice data (O-03)
  POST create/
  POST from-quotation/       {quotation, lines: [{line, quantity}], order_type, warehouse, requested_date}
  PUT  {id}/update/          draft / rejected / credit hold: edit; open: amend (re-approval when it grows)
  DEL  {id}/delete/          draft only
  POST {id}/submit-approval/
  POST {id}/release-credit/  {reason}                  ('sales-orders', 'override-credit')
  POST {id}/hold/ {reason} · {id}/unhold/ · {id}/close/ {reason} · {id}/cancel/ {reason}
  POST {id}/call-off/        {lines: [{line, quantity}], requested_date}   blanket orders
  GET  {id}/advance-receipts/  the customer's advance receipts with what is free to link
  POST {id}/link-advance/    {receipt, amount} · {id}/unlink-advance/ {link}
  GET  {id}/get-history/  ·  get-model-history/
"""
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement

from sales.common.document_service import document_lookups
from sales.common.views import SalesDocumentViewSet
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from sales.sales_order.models import CreditStatus, Fulfilment, SalesOrder, SalesOrderStatus, SalesOrderType
from sales.sales_order.serializers import (
    SalesOrderDetailSerializer, SalesOrderListSerializer, SalesOrderWriteSerializer,
)
from sales.sales_order.utils import sales_order_service as service
from sales.sales_order.utils.sales_order_service import company_warehouses

register_requirement('sales-orders', ['override-credit', 'override-discount'], source='sales.sales_order.views')


class SalesOrderViewSet(SalesDocumentViewSet):
    model = SalesOrder
    feature = 'sales-orders'
    label = 'sales order'
    number_field = 'order_no'
    list_serializer = SalesOrderListSerializer
    detail_serializer = SalesOrderDetailSerializer
    write_serializer = SalesOrderWriteSerializer
    filter_fields = ('status', 'order_type', 'customer', 'salesperson', 'project', 'quotation', 'blanket_order')

    def _save(self, document, data):
        return service.save_sales_order(document, data, self.employee, self.can('override-discount'),
                                        self.can('override-credit'))

    def _created(self, order, operation, message):
        self.audit('CREATE', order, operation=operation)
        return self.respond(order, message, STATUS.HTTP_201_CREATED)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.list_queryset().select_related('quotation')
            return self.paginated(qs.order_by('-document_date', '-order_no'), SalesOrderListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            warehouses = company_warehouses(company).values('id', 'code', 'name')
            return Response({'data': {
                'order_types': [{'value': v, 'label': l} for v, l in SalesOrderType.choices],
                'statuses': [{'value': v, 'label': l} for v, l in SalesOrderStatus.choices],
                'credit_statuses': [{'value': v, 'label': l} for v, l in CreditStatus.choices],
                'fulfilments': [{'value': v, 'label': l} for v, l in Fulfilment.choices],
                'warehouses': list(warehouses),
                'can_override_credit': self.can('override-credit'),
                'can_override_discount': self.can('override-discount'),
                **document_lookups(company),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(SalesOrder, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='availability', permission_classes=[IsAuthenticated])
    def availability(self, request, pk=None):
        try:
            return Response({'data': service.availability(self.get_scoped(SalesOrder, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='credit', permission_classes=[IsAuthenticated])
    def credit(self, request, pk=None):
        try:
            from customer_management.utils.credit_service import customer_exposure
            order = self.get_scoped(SalesOrder, pk)
            exposure = customer_exposure(order.customer, exclude=order)
            exposure['this_order'] = order.base_total if order.needs_credit_check else 0
            exposure['available_after'] = exposure['available'] - exposure['this_order']
            return Response({'data': exposure})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='proforma', permission_classes=[IsAuthenticated])
    def proforma(self, request, pk=None):
        try:
            return Response({'data': service.proforma(self.get_scoped(SalesOrder, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(SalesOrder, pk), pdf_docs.sales_order)

    @require_hrm_permission('sales-orders', 'export')
    @action(detail=True, methods=['GET'], url_path='proforma-pdf', permission_classes=[IsAuthenticated])
    def proforma_pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(SalesOrder, pk), pdf_docs.proforma)

    @require_hrm_permission('sales-orders', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_order(self, request):
        return self._write(request, save=self._save)

    @require_hrm_permission('sales-orders', 'create')
    @action(detail=False, methods=['POST'], url_path='from-quotation', permission_classes=[IsAuthenticated])
    def from_quotation(self, request):
        try:
            from sales.quotation.models import Quotation
            quotation = self.get_scoped(Quotation, request.data.get('quotation'))
            order = service.create_from_quotation(
                quotation, self.employee, request.data.get('lines'), self._header_extras(request, quotation.company))
            return self._created(order, f'create sales order from quotation {quotation.display_no}',
                                 f'Sales order {order.order_no} created from {quotation.display_no}.')
        except Exception as exc:
            return self.error(exc)

    def _header_extras(self, request, company):
        from datetime import date
        extras = {}
        if request.data.get('order_type'):
            extras['order_type'] = request.data['order_type']
        if request.data.get('warehouse'):
            extras['warehouse'] = company_warehouses(company).get(pk=request.data['warehouse'])
        if request.data.get('requested_date'):
            extras['requested_date'] = date.fromisoformat(request.data['requested_date'])
        return extras

    @require_hrm_permission('sales-orders', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_order(self, request, pk=None):
        return self._write(request, pk, save=self._save)

    @require_hrm_permission('sales-orders', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_order(self, request, pk=None):
        try:
            order = self.get_scoped(SalesOrder, pk)
            quotation = order.quotation
            response = self._delete(pk, (SalesOrderStatus.DRAFT,))
            if quotation is not None and response.status_code == 200:
                service.refresh_quotation(quotation)
            return response
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        order = None

        def submit(document):
            nonlocal order
            order = service.submit_sales_order(document, self.employee, self.can('override-credit'))
            return order
        response = self._transition(pk, submit, 'Sales order submitted for approval.', 'submit sales order')
        if order is not None and order.status == SalesOrderStatus.CREDIT_HOLD:
            response.data['message'] = f'Put on credit hold: {order.credit_message}'
        return response

    @require_hrm_permission('sales-orders', 'override-credit')
    @action(detail=True, methods=['POST'], url_path='release-credit', permission_classes=[IsAuthenticated])
    def release_credit(self, request, pk=None):
        return self._transition(pk, lambda o: service.release_credit(o, self.employee, request.data.get('reason')),
                                'Credit hold released; the order is with its approvers.', 'release credit hold')

    @require_hrm_permission('sales-orders', 'hold')
    @action(detail=True, methods=['POST'], url_path='hold', permission_classes=[IsAuthenticated])
    def hold(self, request, pk=None):
        return self._transition(pk, lambda o: service.hold_order(o, self.employee, request.data.get('reason')),
                                'Order put on hold.', 'hold sales order')

    @require_hrm_permission('sales-orders', 'hold')
    @action(detail=True, methods=['POST'], url_path='unhold', permission_classes=[IsAuthenticated])
    def unhold(self, request, pk=None):
        return self._transition(pk, lambda o: service.unhold_order(o, self.employee),
                                'Hold lifted.', 'release sales order hold')

    @require_hrm_permission('sales-orders', 'close')
    @action(detail=True, methods=['POST'], url_path='close', permission_classes=[IsAuthenticated])
    def close(self, request, pk=None):
        return self._transition(pk, lambda o: service.close_order(o, self.employee, request.data.get('reason')),
                                'Order closed.', 'close sales order')

    @require_hrm_permission('sales-orders', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(pk, lambda o: service.cancel_order(o, self.employee, request.data.get('reason')),
                                'Order cancelled.', 'cancel sales order')

    @require_hrm_permission('sales-orders', 'create')
    @action(detail=True, methods=['POST'], url_path='call-off', permission_classes=[IsAuthenticated])
    def call_off(self, request, pk=None):
        try:
            blanket = self.get_scoped(SalesOrder, pk)
            order = service.create_call_off(blanket, self.employee, request.data.get('lines'),
                                            self._header_extras(request, blanket.company))
            return self._created(order, f'call-off from blanket order {blanket.order_no}',
                                 f'Call-off {order.order_no} created.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='advance-receipts', permission_classes=[IsAuthenticated])
    def advance_receipts(self, request, pk=None):
        try:
            from accounting.receipt_management.models import Receipt
            from customer_management.utils.customer_ledger import customer_entity
            order = self.get_scoped(SalesOrder, pk)
            entity = customer_entity(order.customer, create=False)
            receipts = Receipt.objects.filter(
                company=order.company, receipt_type='ADVANCE', payer_subsidiary_entity=entity,
                status__in=service.ADVANCE_RECEIPT_STATUSES).order_by('-receipt_date') if entity else []
            return Response({'data': [{
                'id': str(r.pk), 'receipt_no': r.receipt_no, 'receipt_date': r.receipt_date, 'amount': r.amount,
                'available': service.receipt_available(r, order)} for r in receipts]})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'update')
    @action(detail=True, methods=['POST'], url_path='link-advance', permission_classes=[IsAuthenticated])
    def link_advance(self, request, pk=None):
        def link(order):
            from accounting.receipt_management.models import Receipt
            receipt = Receipt.objects.filter(pk=request.data.get('receipt'), company=order.company).first()
            if receipt is None:
                raise ValueError('Choose an advance receipt of this company.')
            service.link_advance(order, receipt, request.data.get('amount'), self.employee)
        return self._transition(pk, link, 'Advance linked to the order.', 'link advance receipt')

    @require_hrm_permission('sales-orders', 'update')
    @action(detail=True, methods=['POST'], url_path='unlink-advance', permission_classes=[IsAuthenticated])
    def unlink_advance(self, request, pk=None):
        return self._transition(pk, lambda o: service.unlink_advance(o, request.data.get('link')),
                                'Advance unlinked.', 'unlink advance receipt')

    @require_hrm_permission('sales-orders', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(SalesOrder, pk), 'Sales Order')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-orders', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(SalesOrder)
