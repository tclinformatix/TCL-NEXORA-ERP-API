"""
PRODUCTION ORDERS — /api/production/production-orders/   (feature 'production-orders')

  GET  fetch/                 ?company ?search ?status ?item ?source ?sales_order
  GET  lookups/               ?company        statuses, sources, producible items + BOMs in force, warehouses, cost centers
  GET  {id}/detail/
  GET  {id}/availability/     components: required / issued / reserved / available
  POST create/
  POST from-sales-line/       {sales_order_line, quantity?, planned_start?, warehouse?, ...}
  PUT  {id}/update/           draft / rejected only (the snapshot is re-taken)
  DEL  {id}/delete/           draft only
  POST {id}/submit-approval/
  POST {id}/release/          {date?}  freezes the standard cost, holds the components
  POST {id}/complete/
  POST {id}/cancel/           {reason}
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import date

from django.db.models import Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from sales.common.reports import documents as pdf_docs
from sales.common.reports.document_pdf import pdf_endpoint
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.production_order.models import OrderSource, OrderStatus, ProductionOrder
from production.production_order.serializers import OrderDetailSerializer, OrderListSerializer, OrderWriteSerializer
from production.production_order.utils import production_order_service as service


def choices(enum):
    return [{'value': v, 'label': l} for v, l in enum.choices]


def parse_date(value, field='date'):
    from django.core.exceptions import ValidationError
    if not value:
        return None
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValidationError({field: 'Use YYYY-MM-DD.'})


class ProductionOrderViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _detail(self, order, message=None, status=STATUS.HTTP_200_OK, **extra):
        body = {'data': OrderDetailSerializer(order, context={'request': self.request}).data, **extra}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission('production-orders', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(ProductionOrder).select_related(
                'company', 'item', 'item__base_uom', 'bom', 'warehouse', 'sales_order_line__sales_order')
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(order_no__icontains=term) | Q(item__name__icontains=term)
                               | Q(item__sku__icontains=term))
            if p.get('status'):
                wanted = p['status'].split(',')
                unknown = [s for s in wanted if s not in OrderStatus.values]
                if unknown:
                    raise ValueError(f'Unknown status "{unknown[0]}".')
                qs = qs.filter(status__in=wanted)
            if p.get('item'):
                qs = qs.filter(item_id=p['item'])
            if p.get('source'):
                qs = qs.filter(source=p['source'])
            if p.get('sales_order'):
                qs = qs.filter(sales_order_line__sales_order_id=p['sales_order'])
            return self.paginated(qs.order_by('-created_at'), OrderListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from cost_center.models import CostCenter
            from inventory_management.models import Item
            from production.bom.utils.bom_explosion import bom_for
            from production.production_setup.serializers import company_warehouses
            company = self.company_for(request.query_params.get('company'))
            items = []
            for item in (Item.objects.filter(company=company, is_active=True, is_producible=True)
                         .select_related('base_uom').order_by('name')):
                bom = bom_for(item)
                items.append({'id': str(item.pk), 'sku': item.sku, 'name': item.name,
                              'base_uom_symbol': item.base_uom.symbol,
                              'bom': {'id': str(bom.pk), 'code': bom.code, 'version': bom.version,
                                      'output_quantity': bom.output_quantity} if bom else None})
            return Response({'data': {
                'statuses': choices(OrderStatus), 'sources': choices(OrderSource), 'items': items,
                'warehouses': [{'id': str(w.pk), 'name': w.name, 'code': w.code}
                               for w in company_warehouses(company).order_by('name')],
                'cost_centers': [{'id': c.pk, 'name': c.cost_center_name}
                                 for c in CostCenter.objects.filter(company=company).order_by('cost_center_name')],
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(ProductionOrder, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('production-orders', 'export')
    @action(detail=True, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def pdf(self, request, pk=None):
        return pdf_endpoint(request, lambda: self.get_scoped(ProductionOrder, pk), pdf_docs.production_order)

    @require_hrm_permission('production-orders', 'view')
    @action(detail=True, methods=['GET'], url_path='availability', permission_classes=[IsAuthenticated])
    def availability(self, request, pk=None):
        try:
            return Response({'data': service.availability(self.get_scoped(ProductionOrder, pk))})
        except Exception as exc:
            return self.error(exc)

    def _validated(self, data, order=None):
        serializer = OrderWriteSerializer(instance=order, data=data, partial=order is not None)
        serializer.is_valid(raise_exception=True)
        return serializer.validated_data

    @require_hrm_permission('production-orders', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_order(self, request):
        try:
            company = self.company_for(request.data.get('company'))
            order = service.save_order(company, self.employee, self._validated(request.data))
            self.audit('CREATE', order, operation='create production order')
            return self._detail(order, 'Production order created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'create')
    @action(detail=False, methods=['POST'], url_path='from-sales-line', permission_classes=[IsAuthenticated])
    def from_sales_line(self, request):
        try:
            from sales.sales_order.models import SalesOrderLine
            line = SalesOrderLine.objects.select_related('sales_order', 'item', 'uom').filter(
                pk=request.data.get('sales_order_line'),
                sales_order__company__in=self.user_companies).first()
            if line is None:
                raise ValueError('Sales order line not found, or not accessible for your company.')
            data = {k: v for k, v in request.data.items() if k != 'sales_order_line'}
            data['item'] = str(line.item_id)
            data.setdefault('quantity', '1')  # validated shape only; the service sets the open quantity
            validated = self._validated(data)
            if 'quantity' not in request.data:
                validated.pop('quantity')
            order = service.create_from_sales_line(line, self.employee, validated)
            self.audit('CREATE', order, operation=f'production order from {line.sales_order.order_no}')
            return self._detail(order, 'Production order created from the sales order.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_order(self, request, pk=None):
        try:
            order = self.get_scoped(ProductionOrder, pk)
            before = OrderDetailSerializer(order).data
            order = service.save_order(order.company, self.employee, self._validated(request.data, order), order)
            self.audit('UPDATE', order, operation='update production order',
                       changes=self.diff(before, OrderDetailSerializer(order).data))
            return self._detail(order, 'Production order updated.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_order(self, request, pk=None):
        try:
            order = self.get_scoped(ProductionOrder, pk)
            if order.status != OrderStatus.DRAFT:
                raise ValueError('Only a draft production order can be deleted. Cancel it instead.')
            self.audit('DELETE', order, operation='delete production order')
            order.delete()
            return Response({'message': 'Production order deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        try:
            order = service.submit_order(self.get_scoped(ProductionOrder, pk), self.employee)
            self.audit('UPDATE', order, operation='submit production order for approval')
            return self._detail(order, 'Production order submitted for approval.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'release')
    @action(detail=True, methods=['POST'], url_path='release', permission_classes=[IsAuthenticated])
    def release(self, request, pk=None):
        try:
            order, warnings = service.release(self.get_scoped(ProductionOrder, pk), self.employee,
                                              parse_date(request.data.get('date')))
            self.audit('UPDATE', order, operation='release production order')
            return self._detail(order, 'Production order released.', warnings=warnings)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'complete')
    @action(detail=True, methods=['POST'], url_path='complete', permission_classes=[IsAuthenticated])
    def complete(self, request, pk=None):
        try:
            order = service.complete(self.get_scoped(ProductionOrder, pk), self.employee)
            self.audit('UPDATE', order, operation='complete production order')
            return self._detail(order, 'Production order completed.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        try:
            order = service.cancel(self.get_scoped(ProductionOrder, pk), self.employee, request.data.get('reason'))
            self.audit('UPDATE', order, operation='cancel production order')
            return self._detail(order, 'Production order cancelled.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(ProductionOrder, pk), 'Production Order')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('production-orders', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionOrder)
