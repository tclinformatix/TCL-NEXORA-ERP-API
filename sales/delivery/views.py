"""
DELIVERIES API — mounted at /api/sales/deliveries/   (feature 'deliveries')

  GET  fetch/                 ?company ?search ?status ?customer ?sales_order ?warehouse ?date_from ?date_to
  GET  lookups/               ?company        statuses, warehouses, override flag
  GET  order-lines/           ?sales_order    what each order line has left to deliver
  GET  {id}/detail/
  GET  {id}/challan/          delivery challan / truck ticket data
  POST from-order/            {sales_order, warehouse, delivery_date, vehicle_no, driver_*, ticket_no, ship_to,
                               lines: [{line, quantity, bin, batch, serial_numbers}]}
  PUT  {id}/update/           draft: header and lines
  POST {id}/dispatch/         stock out + cost-of-sales voucher; credit block needs ('deliveries','override-credit')
  POST {id}/mark-delivered/   {arrived_at, received_by, notes}
  POST {id}/attachments/      multipart files[] (+ description) · GET {id}/attachments/{att}/download/
  POST {id}/remove-attachment/ {attachment}
  POST {id}/reverse/ {reason} · {id}/cancel/ {reason}
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import datetime

from django.db.models import Q
from django.http import FileResponse
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from permission_manager.registry import register_requirement

from sales.common.views import SalesDocumentViewSet
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from sales.delivery.models import Delivery, DeliveryStatus
from sales.delivery.serializers import DeliveryDetailSerializer, DeliveryListSerializer, DeliveryWriteSerializer
from sales.delivery.utils import delivery_service as service
from sales.sales_order.models import SalesOrder
from sales.sales_order.utils.sales_order_service import company_warehouses

register_requirement('deliveries', 'override-credit', source='sales.delivery.views')


class DeliveryViewSet(SalesDocumentViewSet):
    model = Delivery
    feature = 'deliveries'
    label = 'delivery'
    number_field = 'delivery_no'
    list_serializer = DeliveryListSerializer
    detail_serializer = DeliveryDetailSerializer
    select_related = ('company', 'customer', 'sales_order', 'warehouse')
    filter_fields = ('status', 'customer', 'sales_order', 'warehouse')

    def list_queryset(self):
        p = self.request.query_params
        qs = self.scoped(Delivery).select_related(*self.select_related).prefetch_related('lines')
        if p.get('search'):
            term = p['search'].strip()
            qs = qs.filter(Q(delivery_no__icontains=term) | Q(customer__customer_name__icontains=term)
                           | Q(sales_order__order_no__icontains=term) | Q(vehicle_no__icontains=term)
                           | Q(ticket_no__icontains=term))
        for field in self.filter_fields:
            if p.get(field):
                qs = qs.filter(**{f'{field}__in': p[field].split(',')})
        if p.get('date_from'):
            qs = qs.filter(delivery_date__gte=p['date_from'])
        if p.get('date_to'):
            qs = qs.filter(delivery_date__lte=p['date_to'])
        return qs

    def _header(self, data, company):
        from customer_management.models import CustomerAddress
        header = {k: data[k] for k in ('delivery_date', 'vehicle_no', 'driver_name', 'driver_phone', 'ticket_no',
                                       'notes') if k in data}
        if data.get('warehouse'):
            header['warehouse'] = company_warehouses(company).get(pk=data['warehouse'])
        if 'ship_to' in data:
            header['ship_to'] = CustomerAddress.objects.filter(pk=data['ship_to']).first() if data['ship_to'] else None
        return header

    def _validated(self, request):
        serializer = DeliveryWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        lines = [{**row, 'line': str(row['line'])} for row in data.pop('lines', None) or []] \
            if 'lines' in request.data else None
        return data, lines

    @require_hrm_permission('deliveries', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            return self.paginated(self.list_queryset().order_by('-delivery_date', '-delivery_no'),
                                  DeliveryListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'statuses': [{'value': v, 'label': l} for v, l in DeliveryStatus.choices],
                'warehouses': list(company_warehouses(company).values('id', 'code', 'name')),
                'can_override_credit': self.can('override-credit'),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'view')
    @action(detail=False, methods=['GET'], url_path='order-lines', permission_classes=[IsAuthenticated])
    def order_lines(self, request):
        try:
            order = self.get_scoped(SalesOrder, request.query_params.get('sales_order'))
            return Response({'data': service.deliverable_lines(order)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self.respond(self.get_scoped(Delivery, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('deliveries', 'view')
    @action(detail=True, methods=['GET'], url_path='challan', permission_classes=[IsAuthenticated])
    def challan(self, request, pk=None):
        try:
            return Response({'data': service.challan(self.get_scoped(Delivery, pk))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(Delivery, pk), pdf_docs.challan)

    @require_hrm_permission('deliveries', 'create')
    @action(detail=False, methods=['POST'], url_path='from-order', permission_classes=[IsAuthenticated])
    def from_order(self, request):
        try:
            data, lines = self._validated(request)
            order = self.get_scoped(SalesOrder, data.get('sales_order'))
            delivery = service.create_from_order(order, self.employee, lines, self._header(data, order.company))
            self.audit('CREATE', delivery, operation=f'create delivery from sales order {order.order_no}')
            return self.respond(delivery, f'Delivery {delivery.delivery_no} created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_delivery(self, request, pk=None):
        def update(delivery):
            data, lines = self._validated(request)
            return service.update_delivery(delivery, self.employee, self._header(data, delivery.company), lines)
        return self._transition(pk, update, 'Delivery updated.', 'update delivery')

    @require_hrm_permission('deliveries', 'dispatch')
    @action(detail=True, methods=['POST'], url_path='dispatch', permission_classes=[IsAuthenticated])
    def dispatch_delivery(self, request, pk=None):
        response = self._transition(pk, lambda d: service.dispatch(d, self.employee, self.can('override-credit')),
                                    'Delivery dispatched; the cost-of-sales voucher is with Finance.', 'dispatch delivery')
        if response.status_code == 200 and response.data['data'].get('material_issue_no'):
            response.data['message'] = (f"Issued to the project through material issue "
                                        f"{response.data['data']['material_issue_no']}; its voucher is with Finance.")
        return response

    @require_hrm_permission('deliveries', 'dispatch')
    @action(detail=True, methods=['POST'], url_path='mark-delivered', permission_classes=[IsAuthenticated])
    def mark_delivered(self, request, pk=None):
        def mark(delivery):
            arrived = request.data.get('arrived_at')
            arrived = datetime.fromisoformat(arrived) if arrived else None
            if arrived is not None and arrived.tzinfo is None:
                from django.utils import timezone
                arrived = timezone.make_aware(arrived)
            return service.mark_delivered(delivery, self.employee, arrived, request.data.get('received_by', ''),
                                          request.data.get('notes', ''))
        return self._transition(pk, mark, 'Delivery marked as delivered.', 'mark delivery delivered')

    @require_hrm_permission('deliveries', 'update')
    @action(detail=True, methods=['POST'], url_path='attachments', permission_classes=[IsAuthenticated])
    def attachments(self, request, pk=None):
        def upload(delivery):
            service.add_attachments(delivery, self.employee, request.FILES.getlist('files'),
                                    request.data.get('description', ''))
        return self._transition(pk, upload, 'Proof of delivery uploaded.', 'upload delivery attachment')

    @require_hrm_permission('deliveries', 'update')
    @action(detail=True, methods=['POST'], url_path='remove-attachment', permission_classes=[IsAuthenticated])
    def remove_attachment(self, request, pk=None):
        return self._transition(pk, lambda d: service.remove_attachment(d, request.data.get('attachment')),
                                'File removed.', 'remove delivery attachment')

    @require_hrm_permission('deliveries', 'view')
    @action(detail=True, methods=['GET'], url_path=r'attachments/(?P<attachment_id>[^/.]+)/download',
            permission_classes=[IsAuthenticated])
    def download_attachment(self, request, pk=None, attachment_id=None):
        try:
            delivery = self.get_scoped(Delivery, pk)
            attachment = delivery.attachments.get(pk=attachment_id)
            return FileResponse(attachment.file.open('rb'), as_attachment=True, filename=attachment.original_name,
                                content_type=attachment.content_type)
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('deliveries', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        return self._transition(pk, lambda d: service.reverse(d, self.employee, request.data.get('reason')),
                                'Delivery reversed; the stock is back and the voucher undone.', 'reverse delivery')

    @require_hrm_permission('deliveries', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        return self._transition(pk, lambda d: service.cancel(d, self.employee, request.data.get('reason')),
                                'Delivery cancelled.', 'cancel delivery')

    @require_hrm_permission('deliveries', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(Delivery, pk), 'Delivery')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('deliveries', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(Delivery)
