"""
MRP — /api/production/production-mrp/   (feature 'production-mrp')

  GET  fetch/                       ?company ?status ?search  runs
  GET  lookups/                     ?company  warehouses, projects; ?project → its cost centers
  POST run/                         {company, as_of, horizon_date, warehouse, include_reorder_level, remarks}
  GET  {id}/detail/                 the run and its lines  ?action ?actioned=true|false ?search
  POST {id}/archive/
  POST {id}/create-production-order/  {line}
  POST {id}/create-requisition/       {lines, project, cost_center, to_store, from_store, required_by_date,
                                       priority, remarks}   (also needs requisition-list:create)
  get-model-history/
"""
from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.mrp.models import MrpAction, MrpLine, MrpRun, MrpRunStatus
from production.mrp.serializers import MrpLineSerializer, MrpRunSerializer
from production.mrp.utils import mrp_service as service
from production.production_order.views import parse_date

FEATURE = 'production-mrp'


def _projects(company):
    from project_management.models import Project
    return Project.objects.filter(project_type__company=company)


def _warehouse(company, pk, field):
    from production.production_setup.serializers import company_warehouses
    if not pk:
        return None
    found = company_warehouses(company).filter(pk=pk).first()
    if found is None:
        raise ValidationError({field: 'Not found in this company.'})
    return found


def resolve_requisition(company, data):
    from cost_center.models import CostCenter
    project = _projects(company).filter(pk=data.get('project')).first() if data.get('project') else None
    if data.get('project') and project is None:
        raise ValidationError({'project': 'Not found in this company.'})
    cost_center = (CostCenter.objects.filter(pk=data['cost_center'], cost_center_project=project).first()
                   if data.get('cost_center') and project else None)
    if data.get('cost_center') and cost_center is None:
        raise ValidationError({'cost_center': "Pick one of the project's cost centers."})
    return {'project': project, 'cost_center': cost_center,
            'to_store': _warehouse(company, data.get('to_store'), 'to_store'),
            'from_store': _warehouse(company, data.get('from_store'), 'from_store'),
            'required_by_date': parse_date(data['required_by_date'], 'required_by_date')
            if data.get('required_by_date') else None,
            'priority': data.get('priority'), 'remarks': data.get('remarks')}


class MrpViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _detail(self, run, message=None, status=STATUS.HTTP_200_OK, params=None):
        p = params or {}
        lines = run.lines.select_related('item', 'item__base_uom', 'bom', 'sales_order_line__sales_order',
                                         'production_order', 'requisition')
        if p.get('action'):
            if p['action'] not in MrpAction.values:
                raise ValueError(f'Unknown action "{p["action"]}".')
            lines = lines.filter(action=p['action'])
        if p.get('actioned') in ('true', 'false'):
            done = Q(production_order__isnull=False) | Q(requisition__isnull=False)
            lines = lines.filter(done) if p['actioned'] == 'true' else lines.exclude(done)
        if p.get('search'):
            term = p['search'].strip()
            lines = lines.filter(Q(item__name__icontains=term) | Q(item__sku__icontains=term))
        body = {'data': {**MrpRunSerializer(run).data, 'lines': MrpLineSerializer(lines, many=True).data}}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(MrpRun).select_related('warehouse', 'created_by')
            if p.get('status'):
                if p['status'] not in MrpRunStatus.values:
                    raise ValueError(f'Unknown status "{p["status"]}".')
                qs = qs.filter(status=p['status'])
            if p.get('search'):
                qs = qs.filter(run_no__icontains=p['search'].strip())
            return self.paginated(qs, MrpRunSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from cost_center.models import CostCenter
            from production.production_setup.serializers import company_warehouses
            company = self.company_for(request.query_params.get('company'))
            data = {
                'warehouses': list(company_warehouses(company).filter(is_active=True).order_by('name')
                                   .values('id', 'code', 'name', 'warehouse_type')),
                # Project's primary key is its project_code.
                'projects': list(_projects(company).order_by('project_name').values('project_code', 'project_name')),
                'priorities': ['LOW', 'MEDIUM', 'HIGH', 'URGENT'],
            }
            project = request.query_params.get('project')
            if project:
                data['cost_centers'] = list(CostCenter.objects.filter(
                    cost_center_project__in=_projects(company).filter(pk=project))
                    .order_by('cost_center_name').values('id', 'cost_center_name', 'short_name'))
            return Response({'data': data})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='run', permission_classes=[IsAuthenticated])
    def run(self, request):
        try:
            d = request.data
            company = self.company_for(d.get('company'))
            params = {
                'as_of': parse_date(d['as_of'], 'as_of') if d.get('as_of') else None,
                'horizon_date': parse_date(d['horizon_date'], 'horizon_date') if d.get('horizon_date') else None,
                'warehouse': _warehouse(company, d.get('warehouse'), 'warehouse'),
                'include_reorder_level': str(d.get('include_reorder_level')).lower() in ('true', '1'),
                'remarks': d.get('remarks'),
            }
            mrp = service.run_mrp(company, self.employee, params)
            self.audit('CREATE', mrp, operation='run MRP')
            return self._detail(mrp, f'{mrp.run_no}: {mrp.produce_count} to produce, {mrp.purchase_count} to buy.',
                                STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(MrpRun, pk), params=request.query_params)
        except ValidationError as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='archive', permission_classes=[IsAuthenticated])
    def archive(self, request, pk=None):
        try:
            mrp = service.archive(self.get_scoped(MrpRun, pk))
            self.audit('UPDATE', mrp, operation='archive MRP run')
            return self._detail(mrp, f'{mrp.run_no} archived.')
        except Exception as exc:
            return self.error(exc)

    def _line(self, mrp, line_id):
        line = MrpLine.objects.filter(run=mrp, pk=line_id).first() if line_id else None
        if line is None:
            raise ValidationError({'line': f'Not a line of {mrp.run_no}.'})
        return line

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=True, methods=['POST'], url_path='create-production-order', permission_classes=[IsAuthenticated])
    def create_production_order(self, request, pk=None):
        try:
            mrp = self.get_scoped(MrpRun, pk)
            order = service.create_production_order(self._line(mrp, request.data.get('line')), self.employee)
            self.audit('CREATE', order, operation=f'production order from MRP {mrp.run_no}')
            return Response({'message': f'Production order {order.order_no} created (draft).',
                             'data': {'id': str(order.pk), 'order_no': order.order_no}},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'create')
    @require_hrm_permission('requisition-list', 'create')
    @action(detail=True, methods=['POST'], url_path='create-requisition', permission_classes=[IsAuthenticated])
    def create_requisition(self, request, pk=None):
        try:
            mrp = self.get_scoped(MrpRun, pk)
            data = resolve_requisition(mrp.company, request.data)
            requisition = service.create_requisition(mrp, request.data.get('lines') or [], self.employee, data)
            self.audit('CREATE', requisition, operation=f'requisition from MRP {mrp.run_no}')
            return Response({'message': f'Requisition {requisition.requisition_no} created (draft).',
                             'data': {'id': str(requisition.pk), 'requisition_no': requisition.requisition_no}},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(MrpRun, pk), 'MRP Run')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(MrpRun)
