from django.db import transaction
from django.db.models import Count, Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_config import CompanyConfigViewSetMixin
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.production_setup.models import (
    ProductionAccountingConfig, RateBasis, Routing, WorkCenter, WorkCenterKind,
)
from production.production_setup.serializers import (
    ProductionAccountingConfigSerializer, RoutingDetailSerializer, RoutingListSerializer, RoutingWriteSerializer,
    WorkCenterDetailSerializer, WorkCenterListSerializer, WorkCenterRateSerializer, WorkCenterWriteSerializer,
    company_warehouses,
)
from production.production_setup.utils.routing_service import copy_routing

TRUE = ('true', '1', 'yes')


def choices(enum):
    return [{'value': v, 'label': l} for v, l in enum.choices]


class ProductionAccountingConfigViewSet(CompanyConfigViewSetMixin, viewsets.ViewSet):
    config_model = ProductionAccountingConfig
    serializer_class = ProductionAccountingConfigSerializer

    @require_hrm_permission('production-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        return self.read_config(request)


    def config_lookups(self, company):
        from django.db.models import Q
        from inventory_management.warehouse_management.models import Warehouse
        data = super().config_lookups(company)
        # A warehouse belongs to a company through its project or its cost center.
        data['warehouses'] = list(Warehouse.objects.filter(is_active=True).filter(
            Q(project__project_type__company=company) | Q(cost_center__company=company))
            .distinct().order_by('name').values('id', 'code', 'name', 'warehouse_type'))
        return data

    @require_hrm_permission('production-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        return self.read_lookups(request)

    @require_hrm_permission('production-configuration', 'update')
    @action(detail=False, methods=['POST'], url_path='save', permission_classes=[IsAuthenticated])
    def save(self, request):
        return self.save_config(request)

    @require_hrm_permission('production-configuration', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionAccountingConfig)


class _SetupViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
    """Create / update / detail plumbing shared by work centers and routings."""
    model = None
    detail_serializer = None
    write_serializer = None
    label = ''

    def _detail(self, obj, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': self.detail_serializer(obj, context={'request': self.request}).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    def _create(self, request, operation):
        company = self.company_for(request.data.get('company'))
        with transaction.atomic():
            serializer = self.write_serializer(data=request.data, context={'company': company})
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=company, created_by=self.employee, last_updated_by=self.employee)
        self.audit('CREATE', obj, operation=operation)
        return self._detail(obj, f'{self.label} created.', STATUS.HTTP_201_CREATED)

    def _update(self, request, pk, operation):
        obj = self.get_scoped(self.model, pk)
        before = self.detail_serializer(obj).data
        with transaction.atomic():
            serializer = self.write_serializer(
                instance=obj, data=request.data, partial=True, context={'company': obj.company})
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(last_updated_by=self.employee)
        self.audit('UPDATE', obj, operation=operation, changes=self.diff(before, self.detail_serializer(obj).data))
        return self._detail(obj, f'{self.label} updated.')


class WorkCenterViewSet(_SetupViewSet):
    """
    WORK CENTERS — /api/production/work-centers/   (feature 'work-centers')
      GET fetch/ ?company ?search ?kind ?is_active · lookups/ ?company · {id}/detail/
      POST create/ · PUT {id}/update/ · DEL {id}/delete/ (unused only)
      POST {id}/rates/ · PUT {id}/rates/{rate_id}/ · DEL {id}/rates/{rate_id}/delete/
      GET {id}/get-history/ · get-model-history/
    """
    model = WorkCenter
    detail_serializer = WorkCenterDetailSerializer
    write_serializer = WorkCenterWriteSerializer
    label = 'Work center'

    @require_hrm_permission('work-centers', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(WorkCenter).select_related('company', 'parent', 'warehouse', 'cost_center',
                                                        'capacity_uom')
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term))
            if p.get('kind'):
                qs = qs.filter(kind=p['kind'])
            if p.get('is_active') not in (None, ''):
                qs = qs.filter(is_active=p['is_active'].lower() in TRUE)
            return self.paginated(qs.order_by('code'), WorkCenterListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from cost_center.models import CostCenter
            from inventory_management.models import UnitOfMeasure
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'kinds': choices(WorkCenterKind),
                'rate_bases': choices(RateBasis),
                'parents': list(WorkCenter.objects.filter(company=company, is_active=True)
                                .order_by('code').values('id', 'code', 'name', 'kind')),
                'warehouses': list(company_warehouses(company).filter(is_active=True).distinct()
                                   .order_by('name').values('id', 'code', 'name', 'warehouse_type')),
                'cost_centers': list(CostCenter.objects.filter(company=company).order_by('cost_center_name')
                                     .values('id', 'cost_center_name')),
                'uoms': list(UnitOfMeasure.objects.filter(company=company).order_by('name')
                             .values('id', 'name', 'symbol')),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(WorkCenter, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('work-centers', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_work_center(self, request):
        try:
            return self._create(request, 'create work center')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_work_center(self, request, pk=None):
        try:
            return self._update(request, pk, 'update work center')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_work_center(self, request, pk=None):
        try:
            work_center = self.get_scoped(WorkCenter, pk)
            if work_center.operations.exists() or work_center.children.exists():
                raise ValueError(f'{work_center.code} is used by a routing or has work centers under it. '
                                 'Deactivate it instead.')
            self.audit('DELETE', work_center, operation='delete work center')
            work_center.delete()
            return Response({'message': 'Work center deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'update')
    @action(detail=True, methods=['POST'], url_path='rates', permission_classes=[IsAuthenticated])
    def add_rate(self, request, pk=None):
        try:
            work_center = self.get_scoped(WorkCenter, pk)
            serializer = WorkCenterRateSerializer(data=request.data, context={'work_center': work_center})
            serializer.is_valid(raise_exception=True)
            rate = serializer.save(work_center=work_center, created_by=self.employee)
            self.audit('UPDATE', work_center, operation=f'add rate from {rate.valid_from}',
                       changes={'rate': {'old': None, 'new': WorkCenterRateSerializer(rate).data}})
            return self._detail(work_center, 'Rate added.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path=r'rates/(?P<rate_id>[^/.]+)',
            permission_classes=[IsAuthenticated])
    def update_rate(self, request, pk=None, rate_id=None):
        try:
            work_center = self.get_scoped(WorkCenter, pk)
            rate = work_center.rates.get(pk=rate_id)
            before = WorkCenterRateSerializer(rate).data
            serializer = WorkCenterRateSerializer(
                instance=rate, data=request.data, partial=True, context={'work_center': work_center})
            serializer.is_valid(raise_exception=True)
            rate = serializer.save()
            self.audit('UPDATE', work_center, operation=f'update rate from {rate.valid_from}',
                       changes=self.diff(before, WorkCenterRateSerializer(rate).data))
            return self._detail(work_center, 'Rate updated.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'rates/(?P<rate_id>[^/.]+)/delete',
            permission_classes=[IsAuthenticated])
    def delete_rate(self, request, pk=None, rate_id=None):
        try:
            work_center = self.get_scoped(WorkCenter, pk)
            rate = work_center.rates.get(pk=rate_id)
            self.audit('UPDATE', work_center, operation=f'delete rate from {rate.valid_from}',
                       changes={'rate': {'old': WorkCenterRateSerializer(rate).data, 'new': None}})
            rate.delete()
            return self._detail(work_center, 'Rate deleted.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(WorkCenter, pk), 'Work Center')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('work-centers', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(WorkCenter)


class RoutingViewSet(_SetupViewSet):
    """
    ROUTINGS — /api/production/routings/   (feature 'routings')
      GET fetch/ ?company ?search ?item ?is_active · lookups/ ?company · {id}/detail/
      POST create/ · PUT {id}/update/ (not while an approved/pending BOM uses it) · DEL {id}/delete/
      POST {id}/copy/ {name} · GET {id}/get-history/ · get-model-history/
    """
    model = Routing
    detail_serializer = RoutingDetailSerializer
    write_serializer = RoutingWriteSerializer
    label = 'Routing'

    @require_hrm_permission('routings', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(Routing).select_related('company', 'item').annotate(operation_count=Count('operations'))
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term) | Q(item__name__icontains=term))
            if p.get('item'):
                qs = qs.filter(Q(item_id=p['item']) | Q(item__isnull=True))
            if p.get('is_active') not in (None, ''):
                qs = qs.filter(is_active=p['is_active'].lower() in TRUE)
            return self.paginated(qs.order_by('code'), RoutingListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from inventory_management.models import Item
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'work_centers': list(WorkCenter.objects.filter(company=company, is_active=True)
                                     .order_by('code').values('id', 'code', 'name', 'kind')),
                'items': list(Item.objects.filter(company=company, is_active=True, is_producible=True)
                              .order_by('name').values('id', 'sku', 'name')),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(Routing, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('routings', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_routing(self, request):
        try:
            return self._create(request, 'create routing')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_routing(self, request, pk=None):
        try:
            return self._update(request, pk, 'update routing')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_routing(self, request, pk=None):
        try:
            routing = self.get_scoped(Routing, pk)
            if routing.boms.exists():
                raise ValueError(f'{routing.code} is used by a BOM. Deactivate it instead.')
            self.audit('DELETE', routing, operation='delete routing')
            routing.delete()
            return Response({'message': 'Routing deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'create')
    @action(detail=True, methods=['POST'], url_path='copy', permission_classes=[IsAuthenticated])
    def copy(self, request, pk=None):
        try:
            copy = copy_routing(self.get_scoped(Routing, pk), self.employee, request.data.get('name'))
            self.audit('CREATE', copy, operation='copy routing')
            return self._detail(copy, f'Copied as {copy.code}.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(Routing, pk), 'Routing')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('routings', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(Routing)
