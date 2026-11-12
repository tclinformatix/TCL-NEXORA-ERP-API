"""
OVERHEAD TRUE-UP — /api/production/production-overhead/   (feature 'production-overhead')

  GET  fetch/                 ?company ?status ?search
  GET  lookups/               ?company  open fiscal periods (with whether each already has a run)
  GET  preview/               ?company ?period  the figures a run would hold (nothing saved)
  POST create/                {company, period, remarks}
  GET  {id}/detail/           lines, voucher, drift from the live figures, signatory
  POST {id}/recompute/        draft / rejected only
  POST {id}/submit-approval/  recomputes, then the signatory chain posts it
  POST {id}/cancel/           {reason}  reverses a posted run's voucher
  {id}/get-history/ · get-model-history/
"""
from django.db.models import Q
from django.utils import timezone
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.costing.models import TRUE_UP_LIVE, OverheadTrueUpRun, TrueUpStatus
from production.costing.serializers import TrueUpDetailSerializer, TrueUpListSerializer
from production.costing.utils import overhead_true_up_service as service

FEATURE = 'production-overhead'


def _period(company, period_id):
    from django.core.exceptions import ValidationError
    from accounting.models import FiscalPeriod
    period = FiscalPeriod.objects.filter(pk=period_id, fiscal_year__company=company).select_related(
        'fiscal_year').first() if period_id else None
    if period is None:
        raise ValidationError({'period': 'Select a fiscal period of this company.'})
    return period


class OverheadTrueUpViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _detail(self, run, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': TrueUpDetailSerializer(run, context={'request': self.request}).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(OverheadTrueUpRun).select_related('fiscal_period')
            if p.get('status'):
                if p['status'] not in TrueUpStatus.values:
                    raise ValueError(f'Unknown status "{p["status"]}".')
                qs = qs.filter(status=p['status'])
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(run_no__icontains=term) | Q(fiscal_period__name__icontains=term))
            return self.paginated(qs, TrueUpListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from accounting.models import FiscalPeriod
            company = self.company_for(request.query_params.get('company'))
            taken = dict(OverheadTrueUpRun.objects.filter(company=company, status__in=TRUE_UP_LIVE)
                         .values_list('fiscal_period_id', 'run_no'))
            periods = [{'id': p.pk, 'name': p.name, 'start_date': p.start_date, 'end_date': p.end_date,
                        'run_no': taken.get(p.pk)}
                       # Only periods that have started: a future month has nothing to true-up.
                       for p in FiscalPeriod.objects.filter(fiscal_year__company=company, status='OPEN',
                                                            start_date__lte=timezone.localdate())
                       .order_by('-start_date')]
            return Response({'data': {'periods': periods}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        try:
            company = self.company_for(request.query_params.get('company'))
            period = _period(company, request.query_params.get('period'))
            result = service.compute(company, period.start_date, period.end_date)
            lines = [_line(r) for r in result['lines']]
            return Response({'data': {'period': period.name, 'date_from': period.start_date,
                                      'date_to': period.end_date, 'lines': lines,
                                      'not_configured': result['not_configured'], 'totals': result['totals']}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_run(self, request):
        try:
            company = self.company_for(request.data.get('company'))
            run = service.create_run(company, _period(company, request.data.get('period')), self.employee,
                                     request.data.get('remarks'))
            self.audit('CREATE', run, operation='create overhead true-up')
            return self._detail(run, f'{run.run_no} created.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(OverheadTrueUpRun, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['POST'], url_path='recompute', permission_classes=[IsAuthenticated])
    def recompute(self, request, pk=None):
        try:
            run = service.recompute(self.get_scoped(OverheadTrueUpRun, pk), self.employee)
            self.audit('UPDATE', run, operation='recompute overhead true-up')
            return self._detail(run, f'{run.run_no} recomputed.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        try:
            run = service.submit(self.get_scoped(OverheadTrueUpRun, pk), self.employee)
            self.audit('UPDATE', run, operation='submit overhead true-up')
            return self._detail(run, f'{run.run_no} sent for approval.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        try:
            run = service.cancel_run(self.get_scoped(OverheadTrueUpRun, pk), self.employee,
                                     request.data.get('reason'))
            self.audit('UPDATE', run, operation='cancel overhead true-up')
            return self._detail(run, f'{run.run_no} cancelled.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self.object_history(self.get_scoped(OverheadTrueUpRun, pk), 'Overhead True-up')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(OverheadTrueUpRun)


def _line(row):
    """A computed (unsaved) line in the shape ``TrueUpLineSerializer`` gives a stored one."""
    from production.costing.models import AbsorptionKind
    cc = row['cost_center']
    return {'id': None, 'cost_center': cc.pk, 'cost_center_name': cc.cost_center_name, 'kind': row['kind'],
            'kind_display': AbsorptionKind(row['kind']).label,
            **{k: row[k] for k in ('actual_amount', 'absorbed_amount', 'variance', 'pending_amount', 'spend_detail')}}
