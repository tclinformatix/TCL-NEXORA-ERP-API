"""
PRODUCTION COSTING — /api/production/production-costing/   (feature 'production-costing')

  GET  fetch/          ?company ?status (COMPLETED,CLOSED by default) ?search  orders with their variance
  GET  {id}/cost/      the order's cost sheet (live while open, as closed once closed)
  POST {id}/close/     residual WIP → production variance
  POST {id}/reopen/    {reason}  reverses the variance voucher
  GET  {id}/get-history/, get-model-history/   close/reopen are logged on the production order
"""
from django.db.models import Q
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.costing.utils import production_cost_service as service
from production.production_order.models import OrderStatus, ProductionOrder
from production.production_order.serializers import OrderListSerializer

FEATURE = 'production-costing'


class CostingRowSerializer(OrderListSerializer):
    total_variance = serializers.SerializerMethodField()
    closed_at = serializers.DateTimeField(read_only=True)

    class Meta(OrderListSerializer.Meta):
        fields = OrderListSerializer.Meta.fields + ['total_variance', 'closed_at']

    def get_total_variance(self, obj):
        sheet = obj.cost_sheet if obj.status == OrderStatus.CLOSED else None
        if sheet is not None:
            return sheet.total_variance
        return service.order_cost(obj)['variance']['total']


class ProductionCostingViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            wanted = (p.get('status') or f'{OrderStatus.COMPLETED},{OrderStatus.CLOSED}').split(',')
            qs = (self.scoped(ProductionOrder).filter(status__in=wanted)
                  .select_related('company', 'item', 'item__base_uom', 'bom', 'warehouse',
                                  'sales_order_line__sales_order'))
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(order_no__icontains=term) | Q(item__name__icontains=term))
            return self.paginated(qs.order_by('-completed_at', '-created_at'), CostingRowSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='cost', permission_classes=[IsAuthenticated])
    def cost(self, request, pk=None):
        try:
            order = self.get_scoped(ProductionOrder, pk)
            data = service.order_cost(order)
            sheet = order.cost_sheet if order.status == OrderStatus.CLOSED else None
            if sheet is not None:
                data['closed'] = {
                    'closed_at': sheet.closed_at, 'total_variance': sheet.total_variance,
                    'voucher': {'id': sheet.journal_entry_id, 'doc_no': sheet.journal_entry.doc_no}
                    if sheet.journal_entry_id else None}
            return Response({'data': data})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'close')
    @action(detail=True, methods=['POST'], url_path='close', permission_classes=[IsAuthenticated])
    def close(self, request, pk=None):
        try:
            order, sheet = service.close(self.get_scoped(ProductionOrder, pk), self.employee)
            self.audit('UPDATE', order, operation='close production order')
            return Response({'message': f'{order.order_no} closed.', 'data': service.order_cost(order)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'reopen')
    @action(detail=True, methods=['POST'], url_path='reopen', permission_classes=[IsAuthenticated])
    def reopen(self, request, pk=None):
        try:
            order = service.reopen(self.get_scoped(ProductionOrder, pk), self.employee, request.data.get('reason'))
            self.audit('UPDATE', order, operation='reopen production order')
            return Response({'message': f'{order.order_no} reopened.', 'data': service.order_cost(order)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(ProductionOrder, pk), 'Production Order')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionOrder)
