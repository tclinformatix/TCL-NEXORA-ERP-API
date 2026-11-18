"""
SALES INVOICES API — mounted at /api/sales/invoices/   (feature 'sales-invoices')

  GET  fetch/                 ?company ?search ?status ?source ?payment_status ?customer ?sales_order ?date_from ?date_to
  GET  lookups/               ?company        sources, statuses, warehouses, override flags, form pickers
  GET  invoiceable-deliveries/ ?company ?customer
  GET  order-lines/           ?sales_order    what each order line can still be invoiced for
  GET  {id}/detail/  ·  {id}/mushak/   (Mushak-6.3 tax invoice data)
  POST create/                direct invoice (priced lines; goods need a warehouse)
  POST from-deliveries/       {deliveries: [...], lines?: [{delivery_line, quantity}], document_date, ...}
  POST from-order/            {sales_order, lines: [{line, quantity}] | percent, document_date, ...}
  PUT  {id}/update/           draft / rejected
  PUT  {id}/service-periods/  {lines: [{id, service_start, service_end}]}  deferred revenue (draft / rejected)
  DEL  {id}/delete/           draft only
  POST {id}/submit-approval/  direct invoices are credit-checked: a block needs ('sales-invoices','override-credit')
  POST {id}/reverse/ {reason} · {id}/cancel/ {reason}
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import date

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
from sales.delivery.models import Delivery
from sales.sales_invoice.models import InvoiceSource, InvoiceStatus, PaymentStatus, SalesInvoice
from sales.sales_invoice.serializers import (
    SalesInvoiceDetailSerializer, SalesInvoiceListSerializer, SalesInvoiceWriteSerializer,
)
from sales.sales_invoice.utils import invoice_service as service
from sales.sales_order.models import SalesOrder
from sales.sales_order.utils.sales_order_service import company_warehouses

register_requirement('sales-invoices', ['override-credit', 'override-discount'], source='sales.sales_invoice.views')


class SalesInvoiceViewSet(SalesDocumentViewSet):
    model = SalesInvoice
    feature = 'sales-invoices'
    label = 'invoice'
    number_field = 'invoice_no'
    list_serializer = SalesInvoiceListSerializer
    detail_serializer = SalesInvoiceDetailSerializer
    write_serializer = SalesInvoiceWriteSerializer
    filter_fields = ('status', 'source', 'payment_status', 'customer', 'salesperson', 'project', 'sales_order')

    def _save(self, document, data):
        return service.save_direct(document, data, self.employee, self.can('override-discount'))

    def _header(self, request):
        header = {k: request.data[k] for k in ('customer_reference', 'notes', 'terms', 'vat_challan_no')
                  if k in request.data}
        if request.data.get('document_date'):
            header['document_date'] = date.fromisoformat(request.data['document_date'])
        return header

    def _created(self, invoice, operation):
        self.audit('CREATE', invoice, operation=operation)
        return self.respond(invoice, f'Invoice {invoice.invoice_no} created.', STATUS.HTTP_201_CREATED)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = self.list_queryset().select_related('sales_order')
            return self.paginated(qs.order_by('-document_date', '-invoice_no'), SalesInvoiceListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'sources': [{'value': v, 'label': l} for v, l in InvoiceSource.choices],
                'statuses': [{'value': v, 'label': l} for v, l in InvoiceStatus.choices],
                'payment_statuses': [{'value': v, 'label': l} for v, l in PaymentStatus.choices],
                'warehouses': list(company_warehouses(company).values('id', 'code', 'name')),
                'can_override_credit': self.can('override-credit'),
                'can_override_discount': self.can('override-discount'),
                **document_lookups(company),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=False, methods=['GET'], url_path='invoiceable-deliveries', permission_classes=[IsAuthenticated])
    def invoiceable_deliveries(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            customer = None
            if request.query_params.get('customer'):
                from customer_management.models import Customer
                customer = self.get_scoped(Customer, request.query_params['customer'])
            return Response({'data': service.invoiceable_deliveries(company, customer)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=False, methods=['GET'], url_path='order-lines', permission_classes=[IsAuthenticated])
    def order_lines(self, request):
        try:
            order = self.get_scoped(SalesOrder, request.query_params.get('sales_order'))
            return Response({'data': service.invoiceable_order_lines(order)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(SalesInvoice, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('sales-invoices', 'view')
    @action(detail=True, methods=['GET'], url_path='mushak', permission_classes=[IsAuthenticated])
    def mushak(self, request, pk=None):
        try:
            return Response({'data': service.mushak(self.get_scoped(SalesInvoice, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(SalesInvoice, pk), pdf_docs.mushak)

    @require_hrm_permission('sales-invoices', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_invoice(self, request):
        return self._write(request, save=self._save)

    @require_hrm_permission('sales-invoices', 'create')
    @action(detail=False, methods=['POST'], url_path='from-deliveries', permission_classes=[IsAuthenticated])
    def from_deliveries(self, request):
        try:
            ids = request.data.get('deliveries') or []
            deliveries = [self.get_scoped(Delivery, pk) for pk in ids]
            invoice = service.create_from_deliveries(deliveries, self.employee, self._header(request),
                                                     request.data.get('lines'))
            numbers = ', '.join(d.delivery_no for d in deliveries)
            return self._created(invoice, f'create invoice from deliveries {numbers}')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'create')
    @action(detail=False, methods=['POST'], url_path='from-order', permission_classes=[IsAuthenticated])
    def from_order(self, request):
        try:
            order = self.get_scoped(SalesOrder, request.data.get('sales_order'))
            invoice = service.create_from_order(order, self.employee, self._header(request),
                                                request.data.get('lines'), request.data.get('percent'))
            return self._created(invoice, f'create invoice from sales order {order.order_no}')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_invoice(self, request, pk=None):
        return self._write(request, pk, save=self._save)

    @require_hrm_permission('sales-invoices', 'update')
    @action(detail=True, methods=['PUT'], url_path='service-periods', permission_classes=[IsAuthenticated])
    def service_periods(self, request, pk=None):
        from sales.revenue.utils.deferred_service import set_service_periods
        return self._transition(
            pk, lambda inv: set_service_periods(inv, request.data.get('lines') or [], self.employee),
            'Service periods saved.', 'set service periods')

    @require_hrm_permission('sales-invoices', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_invoice(self, request, pk=None):
        return self._delete(pk, (InvoiceStatus.DRAFT,))

    @require_hrm_permission('sales-invoices', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        return self._transition(pk, lambda i: service.submit_invoice(i, self.employee, self.can('override-credit')),
                                'Invoice submitted for approval.', 'submit sales invoice')

    @require_hrm_permission('sales-invoices', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(pk, lambda i: service.reverse_invoice(i, self.employee, request.data.get('reason')),
                                'Invoice reversed.', 'reverse sales invoice')

    @require_hrm_permission('sales-invoices', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(pk, lambda i: service.cancel_invoice(i, self.employee, request.data.get('reason')),
                                'Invoice cancelled.', 'cancel sales invoice')

    @require_hrm_permission('sales-invoices', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(SalesInvoice, pk), 'Sales Invoice')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('sales-invoices', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(SalesInvoice)

