"""
REVENUE API — mounted at /api/sales/revenue/   (feature 'revenue')

  GET  ledger/ ?company ?date_from ?date_to ?group_by ?source ?customer ?account ?cost_center
               ?include_unposted ?search ?page              revenue lines, grouped summary, total
  GET  schedules/ ?company ?status ?customer  ·  schedules/{id}/
  GET  delivered-not-invoiced/ ?company ?as_of ?customer
  GET  runs/ ?company ?run_type ?status  ·  runs/preview/ ?company ?run_type ?period_end  ·  runs/{id}/
  POST runs/post/ {company, run_type, period_end, notes}          ('revenue', 'approve')
  POST runs/{id}/reverse/ {reason}                                ('revenue', 'reverse')
  GET  runs/{id}/get-history/ · get-model-history/                ('revenue', 'audit-view' / 'audit-view-model')
  GET  invoice-margin/ ?invoice  ·  profit-centers/ ?company ?date_from ?date_to ?include_unposted
  GET  lookups/ ?company
"""
from datetime import date

from django.utils import timezone
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from customer_management.models import Customer
from permission_manager.decorators import require_hrm_permission
from sales.revenue.models import DeferredRevenueSchedule, RevenueRun, RunType, ScheduleStatus
from sales.revenue.utils import accrual_service, deferred_service, margin, revenue_ledger, run_service
from system_manager.utils.document_api import CompanyScopedViewSetMixin



def _date(value, default=None):
    return date.fromisoformat(value) if value else default


def _flag(value):
    return str(value).lower() in ('1', 'true', 'yes')


class RevenueViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):

    def _window(self, p):
        date_to = _date(p.get('date_to'), timezone.localdate())
        return _date(p.get('date_from'), date_to.replace(day=1)), date_to

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='lookups', permission_classes=[IsAuthenticated])
    def lookups(self, request):
        try:
            from sales.sales_setup.models import SalesAccountingConfig
            config = SalesAccountingConfig.objects.filter(
                company=self.company_for(request.query_params.get('company'))).first()
            return Response({'data': {
                'run_types': [{'value': v, 'label': l} for v, l in RunType.choices if v != RunType.ACCRUAL_REVERSAL],
                'sources': [{'value': k, 'label': v} for k, v in revenue_ledger.SOURCE_LABELS.items()],
                'group_by': [{'value': g, 'label': g.replace('_', ' ').title()} for g in revenue_ledger.GROUPS],
                'schedule_statuses': [{'value': v, 'label': l} for v, l in ScheduleStatus.choices],
                'deferred_ready': bool(config and config.deferred_revenue_account_id),
                'accrual_ready': bool(config and config.accrued_revenue_account_id),
            }})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='ledger', permission_classes=[IsAuthenticated])
    def ledger(self, request):
        try:
            p = request.query_params
            company = self.company_for(p.get('company'))
            date_from, date_to = self._window(p)
            customer = self.get_scoped(Customer, p['customer']) if p.get('customer') else None
            rows = revenue_ledger.query(company, date_from, date_to, source=p.get('source'), customer=customer,
                                        account=p.get('account'), cost_center=p.get('cost_center'),
                                        include_unposted=_flag(p.get('include_unposted')),
                                        search=(p.get('search') or '').strip() or None)
            group_by = p.get('group_by') if p.get('group_by') in revenue_ledger.GROUPS else 'source'
            page = self.paginator.paginate_queryset(rows, request, view=self)
            response = self.paginator.get_paginated_response(page)
            response.data['summary'] = revenue_ledger.summarise(rows, group_by)
            response.data['group_by'] = group_by
            response.data['total'] = sum((r['amount'] for r in rows), 0)
            response.data['date_from'], response.data['date_to'] = date_from, date_to
            return response
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='schedules', permission_classes=[IsAuthenticated])
    def schedules(self, request):
        try:
            p = request.query_params
            qs = self.scoped(DeferredRevenueSchedule).select_related('invoice', 'customer', 'item')
            if p.get('status'):
                qs = qs.filter(status__in=p['status'].split(','))
            if p.get('customer'):
                qs = qs.filter(customer_id=p['customer'])
            if p.get('search'):
                qs = qs.filter(invoice__invoice_no__icontains=p['search'].strip())
            page = self.paginator.paginate_queryset(qs.order_by('-service_start'), request, view=self)
            return self.paginator.get_paginated_response([deferred_service.schedule_dict(s) for s in page])
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path=r'schedules/(?P<schedule_id>[^/.]+)',
            permission_classes=[IsAuthenticated])
    def schedule_detail(self, request, schedule_id=None):
        try:
            schedule = self.get_scoped(DeferredRevenueSchedule, schedule_id, 'Schedule')
            return Response({'data': deferred_service.schedule_dict(schedule)})
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='delivered-not-invoiced', permission_classes=[IsAuthenticated])
    def delivered_not_invoiced(self, request):
        try:
            p = request.query_params
            company = self.company_for(p.get('company'))
            customer = self.get_scoped(Customer, p['customer']) if p.get('customer') else None
            rows = [accrual_service.dni_dict(r) for r in accrual_service.delivered_not_invoiced(
                company, _date(p.get('as_of')), customer)]
            return Response({'data': {'rows': rows, 'total': sum((r['amount'] for r in rows), 0)}})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='runs', permission_classes=[IsAuthenticated])
    def runs(self, request):
        try:
            p = request.query_params
            qs = self.scoped(RevenueRun).select_related('journal_entry', 'reverses', 'created_by')
            for field in ('run_type', 'status'):
                if p.get(field):
                    qs = qs.filter(**{f'{field}__in': p[field].split(',')})
            page = self.paginator.paginate_queryset(qs.order_by('-period_end', '-created_at'), request, view=self)
            return self.paginator.get_paginated_response([run_service.run_dict(r) for r in page])
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='runs/preview', permission_classes=[IsAuthenticated])
    def preview(self, request):
        try:
            p = request.query_params
            return Response({'data': run_service.preview(self.company_for(p.get('company')), p.get('run_type'),
                                                         _date(p.get('period_end')))})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'approve')
    @action(detail=False, methods=['POST'], url_path='runs/post', permission_classes=[IsAuthenticated])
    def post_run(self, request):
        try:
            d = request.data
            run = run_service.post_run(self.company_for(d.get('company')), d.get('run_type'),
                                       _date(d.get('period_end')), self.employee, d.get('notes') or '')
            self.audit('CREATE', run, operation=f'post revenue run {run.run_no}')
            return Response({'data': run_service.run_dict(run, detail=True),
                             'message': f'{run.get_run_type_display()} {run.run_no} posted.'},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path=r'runs/(?P<run_id>[^/.]+)/detail',
            permission_classes=[IsAuthenticated])
    def run_detail(self, request, run_id=None):
        try:
            return Response({'data': run_service.run_dict(self.get_scoped(RevenueRun, run_id, 'Run'), detail=True)})
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('revenue', 'reverse')
    @action(detail=False, methods=['POST'], url_path=r'runs/(?P<run_id>[^/.]+)/reverse',
            permission_classes=[IsAuthenticated])
    def reverse_run(self, request, run_id=None):
        try:
            run = run_service.reverse_run(self.get_scoped(RevenueRun, run_id, 'Run'), self.employee,
                                          request.data.get('reason'))
            self.audit('UPDATE', run, operation=f'reverse revenue run {run.run_no}')
            return Response({'data': run_service.run_dict(run, detail=True), 'message': f'{run.run_no} reversed.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'audit-view')
    @action(detail=False, methods=['GET'], url_path=r'runs/(?P<run_id>[^/.]+)/get-history',
            permission_classes=[IsAuthenticated])
    def get_history(self, request, run_id=None):
        try:
            return self.object_history(self.get_scoped(RevenueRun, run_id, 'Run'), 'Revenue Run')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(RevenueRun)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='invoice-margin', permission_classes=[IsAuthenticated])
    def invoice_margin(self, request):
        try:
            from sales.sales_invoice.models import SalesInvoice
            invoice = self.get_scoped(SalesInvoice, request.query_params.get('invoice'), 'Invoice')
            return Response({'data': margin.invoice_margin(invoice)})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission('revenue', 'view')
    @action(detail=False, methods=['GET'], url_path='profit-centers', permission_classes=[IsAuthenticated])
    def profit_centers(self, request):
        try:
            p = request.query_params
            date_from, date_to = self._window(p)
            return Response({'data': margin.profit_center_pnl(self.company_for(p.get('company')), date_from, date_to,
                                                              _flag(p.get('include_unposted')))})
        except Exception as exc:
            return self.error(exc)
