"""
BILLS OF MATERIAL — /api/production/bom/   (feature 'bom')

  GET  fetch/                ?company ?search ?item ?status ?latest
  GET  lookups/              ?company        statuses, producible items, routings, uoms, issue methods, output types
  GET  items/                ?company ?search  component / output items with their base unit
  GET  {id}/detail/
  POST create/
  PUT  {id}/update/          draft / rejected only
  DEL  {id}/delete/          draft only
  POST {id}/submit-approval/
  POST {id}/new-version/     {valid_from}
  POST {id}/archive/
  GET  {id}/explode/         ?quantity ?date ?levels
  GET  {id}/cost-rollup/     ?quantity ?date ?levels
  GET  {id}/get-history/  ·  get-model-history/
"""
from datetime import date

from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.bom.models import BillOfMaterial, BOMStatus, IssueMethod, OutputType
from production.bom.serializers import BOMDetailSerializer, BOMListSerializer, BOMWriteSerializer
from production.bom.utils import bom_service as service
from production.bom.utils.bom_explosion import explode
from production.bom.utils.cost_rollup import rollup

TRUE = ('true', '1', 'yes')


def choices(enum):
    return [{'value': v, 'label': l} for v, l in enum.choices]


def preview_args(params):
    """``quantity``, ``on_date`` and ``max_levels`` from the query string, rejecting garbage."""
    from decimal import Decimal, InvalidOperation
    from django.core.exceptions import ValidationError
    try:
        quantity = Decimal(params['quantity']) if params.get('quantity') else None
        on_date = date.fromisoformat(params['date']) if params.get('date') else None
        levels = int(params['levels']) if params.get('levels') else None
    except (InvalidOperation, ValueError):
        raise ValidationError('Quantity, date (YYYY-MM-DD) or levels is not valid.')
    if quantity is not None and (not quantity.is_finite() or quantity <= 0):
        raise ValidationError('Quantity must be greater than zero.')
    if levels is not None and levels < 1:
        raise ValidationError('Levels must be 1 or more.')
    return quantity, on_date, levels


class BillOfMaterialViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _detail(self, bom, message=None, status=STATUS.HTTP_200_OK, **extra):
        body = {'data': BOMDetailSerializer(bom, context={'request': self.request}).data, **extra}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission('bom', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = (self.scoped(BillOfMaterial).select_related('company', 'item', 'output_uom', 'routing')
                  .annotate(component_count=Count('components')))
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(code__icontains=term) | Q(name__icontains=term) | Q(item__name__icontains=term)
                               | Q(item__sku__icontains=term))
            if p.get('item'):
                qs = qs.filter(item_id=p['item'])
            if p.get('status'):
                if p['status'] not in BOMStatus.values:
                    raise ValueError(f'Unknown status "{p["status"]}".')
                qs = qs.filter(status=p['status'])
            if p.get('latest', '').lower() in TRUE:
                newest = (BillOfMaterial.objects.filter(company=OuterRef('company'), code=OuterRef('code'))
                          .values('code').annotate(v=Max('version')).values('v'))
                qs = qs.filter(version=Subquery(newest))
            return self.paginated(qs.order_by('code', '-version'), BOMListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from inventory_management.models import Item, UnitOfMeasure
            from production.production_setup.models import Routing
            company = self.company_for(request.query_params.get('company'))
            return Response({'data': {
                'statuses': choices(BOMStatus),
                'issue_methods': choices(IssueMethod),
                'output_types': choices(OutputType),
                'producible_items': [
                    {'id': str(i.pk), 'sku': i.sku, 'name': i.name, 'base_uom': str(i.base_uom_id),
                     'base_uom_symbol': i.base_uom.symbol}
                    for i in Item.objects.filter(company=company, is_active=True, is_producible=True)
                    .select_related('base_uom').order_by('name')],
                'routings': [
                    {'id': str(r.pk), 'code': r.code, 'name': r.name, 'item': str(r.item_id) if r.item_id else None,
                     'operations': list(r.operations.order_by('sequence').values('sequence', 'name'))}
                    for r in Routing.objects.filter(company=company, is_active=True).order_by('code')],
                'uoms': list(UnitOfMeasure.objects.filter(company=company).order_by('name')
                             .values('id', 'name', 'symbol')),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'view')
    @action(detail=False, methods=['GET'], url_path='items', permission_classes=[IsAuthenticated])
    def items(self, request):
        try:
            from inventory_management.models import Item
            company = self.company_for(request.query_params.get('company'))
            qs = Item.objects.filter(company=company, is_active=True, is_service=False).select_related('base_uom')
            if request.query_params.get('search'):
                term = request.query_params['search'].strip()
                qs = qs.filter(Q(name__icontains=term) | Q(sku__icontains=term))
            return Response({'data': [{
                'id': str(i.pk), 'sku': i.sku, 'name': i.name, 'is_producible': i.is_producible,
                'base_uom': str(i.base_uom_id), 'base_uom_symbol': i.base_uom.symbol,
            } for i in qs.order_by('name')[:50]]})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(BillOfMaterial, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('bom', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_bom(self, request):
        try:
            company = self.company_for(request.data.get('company'))
            with transaction.atomic():
                serializer = BOMWriteSerializer(data=request.data, context={'company': company})
                serializer.is_valid(raise_exception=True)
                bom = serializer.save(company=company, created_by=self.employee, last_updated_by=self.employee)
            self.audit('CREATE', bom, operation='create BOM')
            return self._detail(bom, 'BOM created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_bom(self, request, pk=None):
        try:
            bom = self.get_scoped(BillOfMaterial, pk)
            before = BOMDetailSerializer(bom).data
            with transaction.atomic():
                serializer = BOMWriteSerializer(
                    instance=bom, data=request.data, partial=True, context={'company': bom.company})
                serializer.is_valid(raise_exception=True)
                bom = serializer.save(last_updated_by=self.employee)
            self.audit('UPDATE', bom, operation='update BOM', changes=self.diff(before, BOMDetailSerializer(bom).data))
            return self._detail(bom, 'BOM updated.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_bom(self, request, pk=None):
        try:
            bom = self.get_scoped(BillOfMaterial, pk)
            if bom.status != BOMStatus.DRAFT:
                raise ValueError('Only a draft BOM can be deleted. Archive an approved one instead.')
            self.audit('DELETE', bom, operation='delete BOM')
            bom.delete()
            return Response({'message': 'BOM deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        try:
            bom, warnings = service.submit_bom(self.get_scoped(BillOfMaterial, pk), self.employee)
            self.audit('UPDATE', bom, operation='submit BOM for approval')
            return self._detail(bom, 'BOM submitted for approval.', warnings=warnings)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'create')
    @action(detail=True, methods=['POST'], url_path='new-version', permission_classes=[IsAuthenticated])
    def make_new_version(self, request, pk=None):
        try:
            valid_from = request.data.get('valid_from')
            copy = service.new_version(self.get_scoped(BillOfMaterial, pk), self.employee,
                                       date.fromisoformat(valid_from) if valid_from else None)
            self.audit('CREATE', copy, operation=f'new BOM version {copy.version}')
            return self._detail(copy, f'Version {copy.version} created as a draft.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'update')
    @action(detail=True, methods=['POST'], url_path='archive', permission_classes=[IsAuthenticated])
    def archive(self, request, pk=None):
        try:
            bom = service.archive_bom(self.get_scoped(BillOfMaterial, pk), self.employee)
            self.audit('UPDATE', bom, operation='archive BOM')
            return self._detail(bom, 'BOM archived.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'view')
    @action(detail=True, methods=['GET'], url_path='explode', permission_classes=[IsAuthenticated])
    def explode(self, request, pk=None):
        try:
            quantity, on_date, levels = preview_args(request.query_params)
            bom = self.get_scoped(BillOfMaterial, pk)
            return Response({'data': explode(bom, quantity, on_date, max_levels=levels)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'view')
    @action(detail=True, methods=['GET'], url_path='cost-rollup', permission_classes=[IsAuthenticated])
    def cost_rollup(self, request, pk=None):
        try:
            quantity, on_date, levels = preview_args(request.query_params)
            bom = self.get_scoped(BillOfMaterial, pk)
            return Response({'data': rollup(bom, quantity, on_date, max_levels=levels)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(BillOfMaterial, pk), 'Bill of Material')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('bom', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(BillOfMaterial)
