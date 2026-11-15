"""
Production report picker lookups — paginated/searchable option sources for the hub's filter dropdowns.

Same contract as ``procurement.reports.base.lookup_views`` (``?search=&page=`` →
``{'results': [{'id', 'label'}], 'next': bool}``); warehouses are reused, producible items, work centers and
production orders are added. Gated on ``production-reports``.

Base path ``/api/production/reports/lookups/``.
"""
import logging

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from procurement.reports.base.lookup_views import ProcurementReportLookupUtils
from system_manager.error_flattener import flatten_error

from .views import REPORT_FEATURE

logger = logging.getLogger(__name__)


class ProductionReportLookupUtils(ProcurementReportLookupUtils):

    def producible_items(self):
        from inventory_management.models import Item
        company_id = self._require_company()
        qs = self._apply_id(Item.objects.filter(company__id=company_id, is_producible=True))
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        qs = qs.order_by('name').values('id', 'name', 'sku')
        return self._paginate(qs, lambda i: {
            'id': str(i['id']), 'label': f"{i['name']} ({i['sku']})" if i['sku'] else i['name']})

    def work_centers(self):
        from production.production_setup.models import WorkCenter
        company_id = self._require_company()
        qs = self._apply_id(WorkCenter.objects.filter(company_id=company_id))
        search = self._search()
        if search:
            qs = qs.filter(Q(name__icontains=search) | Q(code__icontains=search))
        qs = qs.order_by('code').values('id', 'code', 'name')
        return self._paginate(qs, lambda w: {'id': str(w['id']), 'label': f"{w['code']} — {w['name']}"})

    def production_orders(self):
        from production.production_order.models import ProductionOrder
        company_id = self._require_company()
        qs = self._apply_id(ProductionOrder.objects.filter(company_id=company_id).exclude(status='CANCELLED'))
        search = self._search()
        if search:
            qs = qs.filter(Q(order_no__icontains=search) | Q(item__name__icontains=search))
        qs = qs.order_by('-planned_start', '-order_no').values('id', 'order_no', 'item__name')
        return self._paginate(qs, lambda o: {'id': str(o['id']), 'label': f"{o['order_no']} — {o['item__name']}"})


class ProductionReportLookupViewSet(viewsets.ViewSet):
    """Read-only picker sources for the production reports hub's filter panel."""

    @property
    def utils(self):
        return ProductionReportLookupUtils(self.request)

    def _respond(self, fn, label):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('Error fetching %s lookup. %s', label, flatten_error(e), exc_info=True)
            return Response({'error': 'Unexpected error while loading the options.'},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='producible-items', permission_classes=[IsAuthenticated])
    def producible_items(self, request):
        return self._respond(lambda: self.utils.producible_items(), 'producible items')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='work-centers', permission_classes=[IsAuthenticated])
    def work_centers(self, request):
        return self._respond(lambda: self.utils.work_centers(), 'work centers')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='production-orders', permission_classes=[IsAuthenticated])
    def production_orders(self, request):
        return self._respond(lambda: self.utils.production_orders(), 'production orders')

    @require_hrm_permission(REPORT_FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='warehouses', permission_classes=[IsAuthenticated])
    def warehouses(self, request):
        return self._respond(lambda: self.utils.warehouses(), 'warehouses')
