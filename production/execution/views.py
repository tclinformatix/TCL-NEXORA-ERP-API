"""
PRODUCTION EXECUTION — /api/production/   (feature 'production-execution')

  production-issues/      fetch/ ?company ?order ?kind ?status ?search · {id}/detail/ · create/ {order, kind, lines…}
                          {id}/update/ · {id}/delete/ (draft) · {id}/post/ · {id}/cancel/ {reason}
  operation-logs/         fetch/ ?company ?order ?status · create/ {order, operation, hours…} · {id}/cancel/ {reason}
  production-receipts/    fetch/ ?company ?order ?status ?search · {id}/detail/ · create/ · {id}/update/
                          {id}/delete/ (draft) · {id}/submit-approval/ · {id}/qc-release/ · {id}/qc-reject/
                          {id}/cancel/ {reason}
  each: {id}/get-history/ · get-model-history/
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from rest_framework import status as STATUS, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.document_api import CompanyScopedViewSetMixin

from production.execution.models import IssueStatus, OperationLog, ProductionIssue, ProductionReceipt, ReceiptStatus
from production.execution.serializers import (
    IssueSerializer, LogSerializer, ReceiptDetailSerializer, ReceiptListSerializer,
)
from production.execution.utils import issue_service, log_service, receipt_service
from production.production_order.models import ProductionOrder
from production.production_order.views import parse_date

FEATURE = 'production-execution'


def resolve(company, data):
    """Request JSON → service input: warehouse, bins, batches and dates as objects, checked for the company."""
    from inventory_management.models import Batch
    from inventory_management.warehouse_management.models import BinLocation
    from production.production_setup.serializers import company_warehouses
    out = dict(data)
    if data.get('warehouse'):
        out['warehouse'] = company_warehouses(company).filter(pk=data['warehouse']).first()
        if out['warehouse'] is None:
            raise ValidationError({'warehouse': 'Not found in this company.'})
    for field in ('issue_date', 'receipt_date', 'log_date'):
        if field in data:
            out[field] = parse_date(data[field], field)
    lines = []
    for raw in data.get('lines') or []:
        line = dict(raw)
        if raw.get('bin'):
            line['bin'] = BinLocation.objects.filter(pk=raw['bin']).first()
            if line['bin'] is None or (out.get('warehouse') and line['bin'].warehouse_id != out['warehouse'].pk):
                raise ValidationError('A bin is not in the chosen warehouse.')
        if raw.get('batch'):
            line['batch'] = Batch.objects.filter(pk=raw['batch'], company=company).first()
            if line['batch'] is None:
                raise ValidationError('A batch was not found in this company.')
        for field in ('manufacture_date', 'expiry_date'):
            if raw.get(field):
                line[field] = parse_date(raw[field], field)
        lines.append(line)
    out['lines'] = lines
    return out


class _ExecutionViewSet(CompanyScopedViewSetMixin, viewsets.ViewSet):
    model = None
    label = ''

    def _order(self, order_id):
        return self.get_scoped(ProductionOrder, order_id, 'Production order')

    def _history(self, pk):
        return self.object_history(self.get_scoped(self.model, pk), self.label)


class ProductionIssueViewSet(_ExecutionViewSet):
    model, label = ProductionIssue, 'Production Issue'

    def _detail(self, issue, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': IssueSerializer(issue).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(ProductionIssue).select_related('order', 'order__item', 'warehouse', 'receipt',
                                                             'journal_entry').prefetch_related('lines__item')
            if p.get('order'):
                qs = qs.filter(order_id=p['order'])
            if p.get('kind'):
                qs = qs.filter(kind=p['kind'])
            if p.get('status'):
                qs = qs.filter(status=p['status'])
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(issue_no__icontains=term) | Q(order__order_no__icontains=term))
            return self.paginated(qs, IssueSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(ProductionIssue, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_issue(self, request):
        try:
            order = self._order(request.data.get('order'))
            # Save and post together: a post refused for stock must not leave a draft behind.
            with transaction.atomic():
                issue = issue_service.save_issue(order, self.employee, resolve(order.company, request.data))
                self.audit('CREATE', issue, operation=f'create production {issue.kind.lower()}')
                if request.data.get('post'):
                    issue = issue_service.post_issue(issue, self.employee)
                    self.audit('UPDATE', issue, operation=f'post production {issue.kind.lower()}')
            return self._detail(issue, f'{issue.get_kind_display()} {issue.issue_no} saved.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_issue(self, request, pk=None):
        try:
            issue = self.get_scoped(ProductionIssue, pk)
            issue = issue_service.save_issue(issue.order, self.employee, resolve(issue.company, request.data), issue)
            self.audit('UPDATE', issue, operation='update production issue')
            return self._detail(issue, 'Saved.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_issue(self, request, pk=None):
        try:
            issue = self.get_scoped(ProductionIssue, pk)
            if issue.status != IssueStatus.DRAFT:
                raise ValueError('Only a draft can be deleted. Cancel a posted one instead.')
            self.audit('DELETE', issue, operation='delete production issue')
            issue.delete()
            return Response({'message': 'Deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'post')
    @action(detail=True, methods=['POST'], url_path='post', permission_classes=[IsAuthenticated])
    def post_issue(self, request, pk=None):
        try:
            issue = issue_service.post_issue(self.get_scoped(ProductionIssue, pk), self.employee)
            self.audit('UPDATE', issue, operation=f'post production {issue.kind.lower()}')
            return self._detail(issue, f'{issue.issue_no} posted.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        try:
            issue = issue_service.cancel_issue(self.get_scoped(ProductionIssue, pk), self.employee,
                                               request.data.get('reason'))
            self.audit('UPDATE', issue, operation='cancel production issue')
            return self._detail(issue, f'{issue.issue_no} cancelled.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self._history(pk)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionIssue)


class OperationLogViewSet(_ExecutionViewSet):
    model, label = OperationLog, 'Operation Log'

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(OperationLog).select_related('order', 'order__item', 'operation__work_center',
                                                          'journal_entry')
            if p.get('order'):
                qs = qs.filter(order_id=p['order'])
            if p.get('status'):
                qs = qs.filter(status=p['status'])
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(log_no__icontains=term) | Q(order__order_no__icontains=term))
            return self.paginated(qs, LogSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_log(self, request):
        try:
            order = self._order(request.data.get('order'))
            data = dict(request.data)
            data['log_date'] = parse_date(request.data.get('log_date'), 'log_date')
            log = log_service.log_operation(order, self.employee, data)
            self.audit('CREATE', log, operation='log production operation')
            return Response({'data': LogSerializer(log).data, 'message': f'{log.log_no} posted.'},
                            status=STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        try:
            log = log_service.cancel_log(self.get_scoped(OperationLog, pk), self.employee, request.data.get('reason'))
            self.audit('UPDATE', log, operation='cancel operation log')
            return Response({'data': LogSerializer(log).data, 'message': f'{log.log_no} cancelled.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self._history(pk)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(OperationLog)


class ProductionReceiptViewSet(_ExecutionViewSet):
    model, label = ProductionReceipt, 'Production Receipt'

    def _detail(self, receipt, message=None, status=STATUS.HTTP_200_OK):
        body = {'data': ReceiptDetailSerializer(receipt, context={'request': self.request}).data}
        if message:
            body['message'] = message
        return Response(body, status=status)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            p = request.query_params
            qs = self.scoped(ProductionReceipt).select_related('order', 'order__item', 'warehouse')
            if p.get('order'):
                qs = qs.filter(order_id=p['order'])
            if p.get('status'):
                if p['status'] not in ReceiptStatus.values:
                    raise ValueError(f'Unknown status "{p["status"]}".')
                qs = qs.filter(status=p['status'])
            if p.get('search'):
                term = p['search'].strip()
                qs = qs.filter(Q(receipt_no__icontains=term) | Q(order__order_no__icontains=term))
            return self.paginated(qs, ReceiptListSerializer)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            return self._detail(self.get_scoped(ProductionReceipt, pk))
        except Exception as exc:
            return self.error(exc, STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission(FEATURE, 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_receipt(self, request):
        try:
            order = self._order(request.data.get('order'))
            receipt = receipt_service.save_receipt(order, self.employee, resolve(order.company, request.data))
            self.audit('CREATE', receipt, operation='create production receipt')
            return self._detail(receipt, f'Receipt {receipt.receipt_no} saved.', STATUS.HTTP_201_CREATED)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_receipt(self, request, pk=None):
        try:
            receipt = self.get_scoped(ProductionReceipt, pk)
            receipt = receipt_service.save_receipt(receipt.order, self.employee,
                                                   resolve(receipt.company, request.data), receipt)
            self.audit('UPDATE', receipt, operation='update production receipt')
            return self._detail(receipt, 'Receipt saved.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_receipt(self, request, pk=None):
        try:
            receipt = self.get_scoped(ProductionReceipt, pk)
            if receipt.status != ReceiptStatus.DRAFT:
                raise ValueError('Only a draft receipt can be deleted. Cancel it instead.')
            self.audit('DELETE', receipt, operation='delete production receipt')
            receipt_service.delete_draft(receipt)
            return Response({'message': 'Receipt deleted.'})
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        try:
            receipt = receipt_service.submit_receipt(self.get_scoped(ProductionReceipt, pk), self.employee)
            self.audit('UPDATE', receipt, operation='submit production receipt for approval')
            return self._detail(receipt, 'Receipt submitted for approval.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'qc')
    @action(detail=True, methods=['POST'], url_path='qc-release', permission_classes=[IsAuthenticated])
    def qc_release(self, request, pk=None):
        try:
            receipt = receipt_service.qc_release(self.get_scoped(ProductionReceipt, pk), self.employee,
                                                 request.data.get('lines'))
            self.audit('UPDATE', receipt, operation='QC release production receipt')
            return self._detail(receipt, 'Released from QC.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'qc')
    @action(detail=True, methods=['POST'], url_path='qc-reject', permission_classes=[IsAuthenticated])
    def qc_reject(self, request, pk=None):
        try:
            receipt = receipt_service.qc_reject(self.get_scoped(ProductionReceipt, pk), self.employee,
                                                request.data.get('reason'), request.data.get('lines'))
            self.audit('UPDATE', receipt, operation='QC reject production receipt')
            return self._detail(receipt, 'Rejected by QC and written off.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel', permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        try:
            receipt = receipt_service.cancel_receipt(self.get_scoped(ProductionReceipt, pk), self.employee,
                                                     request.data.get('reason'))
            self.audit('UPDATE', receipt, operation='cancel production receipt')
            return self._detail(receipt, f'{receipt.receipt_no} cancelled.')
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            return self._history(pk)
        except Exception as exc:
            return self.error(exc)

    @require_hrm_permission(FEATURE, 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        return self.model_history(ProductionReceipt)
