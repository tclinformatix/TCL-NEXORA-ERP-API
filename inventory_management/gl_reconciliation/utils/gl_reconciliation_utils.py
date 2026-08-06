"""
GL Reconciliation Utils
=======================
Request-scoped CRUD + lifecycle wrapper over InventoryReconciliationService.
Follows the StockAdjustmentUtils / MaterialIssueUtils pattern: the ViewSet stays thin,
this class resolves the actor and company and shapes the HTTP responses.
"""

import logging
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework import status as STATUS
from rest_framework.response import Response

from authentication.user_handler import UserHandler
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from inventory_management.gl_reconciliation.models import (
    InventoryControlAccount, InventoryGLReconciliation, InventoryReconciliationLine,
    ReconciliationStatus, RoutedDocumentType, VarianceBucket,
)
from inventory_management.gl_reconciliation.serializers.gl_reconciliation_serializers import (
    InventoryControlAccountSerializer, InventoryGLReconciliationDetailSerializer,
)
from inventory_management.gl_reconciliation.utils.control_account_registry import (
    ControlAccountRegistry,
)
from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
    InventoryReconciliationService,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class GLReconciliationUtils:

    def __init__(self, request):
        self.request = request
        self._service = InventoryReconciliationService()
        self._registry = ControlAccountRegistry()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_locations = self.user_access_service_utils.get_user_location()[1]

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_employee(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id).order_by('-created_at').first()
        except Exception:
            pass
        return None

    @staticmethod
    def _company_id(params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        return company_id

    # ── lookups ────────────────────────────────────────────────────────────────

    def utility_information(self):
        from accounting.models import FiscalPeriod
        from cost_center.models import CostCenter
        from inventory_management.warehouse_management.models import Warehouse

        information = {
            'statuses': dict(ReconciliationStatus.choices),
            'buckets': dict(VarianceBucket.choices),
            'routed_document_types': dict(RoutedDocumentType.choices),
            'comapanies': CompanyModelSnapshotListSerializer(self.user_companies, many=True).data,
        }
        company_id = self.request.query_params.get('company_id')
        if company_id:
            information['periods'] = list(
                FiscalPeriod.objects.filter(fiscal_year__company__id=company_id)
                .order_by('-start_date')
                .values('id', 'name', 'start_date', 'end_date', 'status')[:36]
            )
            information['warehouses'] = list(
                Warehouse.objects.filter(
                    project__project_type__company__id=company_id,
                    project__project_location__in=self.user_locations
                ).values('id', 'code', 'name')
            )
            # Needed when a variance is routed to a Stock Adjustment — its journal
            # cannot post without a cost center.
            information['cost_centers'] = list(
                CostCenter.objects.filter(
                    cost_center_type__company__id=company_id,
                    cost_center_project__project_location__in=self.user_locations
                ).values('id', 'cost_center_name')
            )
        return information

    # ── preview (no document) ──────────────────────────────────────────────────

    def preview(self, params):
        company_id = self._company_id(params)
        as_of = params.get('as_of') or None
        warehouse_id = params.get('warehouse') or None
        detailed = str(params.get('detailed', 'true')).lower() != 'false'
        return self._service.preview(
            company_id, as_of=as_of, warehouse_id=warehouse_id, detailed=detailed,
        )

    # ── reconciliation CRUD ────────────────────────────────────────────────────

    def fetch(self, params):
        qs = InventoryGLReconciliation.objects.select_related(
            'company', 'period').all()
        if params.get('company_id'):
            qs = qs.filter(company__id=params['company_id'])
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('period'):
            qs = qs.filter(period_id=params['period'])
        if params.get('date_from'):
            qs = qs.filter(as_of_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(as_of_date__lte=params['date_to'])
        if params.get('search'):
            qs = qs.filter(
                Q(reconciliation_no__icontains=params['search'])
                | Q(period__name__icontains=params['search'])
            )
        return qs

    def get_reconciliation(self, pk):
        recon = InventoryGLReconciliation.objects.filter(pk=pk).prefetch_related(
            'lines', 'actions').select_related('company', 'period').first()
        if not recon:
            return None, 'Reconciliation not found.'
        return recon, None

    def create(self, data):
        from accounting.models import FiscalPeriod

        try:
            employee = self._get_employee()
            if not employee:
                raise ValidationError('Could not resolve the acting employee.')
            company = CompanyModelSnapShot.objects.filter(id=data.get('company_id')).first()
            if not company:
                raise ValidationError('Company not found.')
            period = FiscalPeriod.objects.filter(id=data.get('period_id')).first()
            if not period:
                raise ValidationError('Fiscal period not found.')

            recon = self._service.create_for_period(
                company=company, period=period, employee=employee,
                as_of=data.get('as_of_date') or None,
                remarks=data.get('remarks'),
            )
            return Response(
                {'data': InventoryGLReconciliationDetailSerializer(recon).data},
                status=STATUS.HTTP_201_CREATED,
            )
        except Exception as e:
            logger.error('create reconciliation failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def _mutate(self, pk, fn, *args, **kwargs):
        """Shared shape for the lifecycle actions — resolve, run, serialize, or 400."""
        recon, error = self.get_reconciliation(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            fn(recon, *args, **kwargs)
            recon.refresh_from_db()
            return Response(
                {'data': InventoryGLReconciliationDetailSerializer(recon).data},
                status=STATUS.HTTP_200_OK,
            )
        except Exception as e:
            logger.error('reconciliation action failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def run(self, pk):
        return self._mutate(pk, self._service.run, employee=self._get_employee())

    def submit(self, pk):
        return self._mutate(pk, self._service.submit, self._get_employee())

    def approve(self, pk):
        return self._mutate(pk, self._service.approve, self._get_employee())

    def reject(self, pk, data):
        return self._mutate(pk, self._service.reject, self._get_employee(),
                            data.get('reason'))

    def reopen(self, pk, data):
        return self._mutate(pk, self._service.reopen, self._get_employee(),
                            data.get('reason'))

    def set_override_reason(self, pk, data):
        def _apply(recon):
            if not recon.is_editable:
                raise ValidationError('Only an open reconciliation can record an override.')
            recon.override_reason = data.get('override_reason')
            recon.last_updated_by = self._get_employee()
            recon.save()
        return self._mutate(pk, _apply)

    # ── remediation ────────────────────────────────────────────────────────────

    def route_line(self, pk, data):
        from cost_center.models import CostCenter
        from inventory_management.warehouse_management.models import Warehouse

        recon, error = self.get_reconciliation(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            line = InventoryReconciliationLine.objects.filter(
                pk=data.get('line_id'), reconciliation=recon).first()
            if not line:
                raise ValidationError('Reconciling line not found on this reconciliation.')

            result = self._service.route_line(
                reconciliation=recon, line=line, employee=self._get_employee(),
                document_type=data.get('document_type') or None,
                warehouse=(Warehouse.objects.filter(id=data['warehouse_id']).first()
                           if data.get('warehouse_id') else None),
                cost_center=(CostCenter.objects.filter(id=data['cost_center_id']).first()
                             if data.get('cost_center_id') else None),
                notes=data.get('notes'),
            )
            result.pop('action', None)  # the model instance is not serialisable as-is
            return Response({'data': result}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('route line failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── control account registry ───────────────────────────────────────────────

    def fetch_control_accounts(self, params):
        qs = InventoryControlAccount.objects.select_related('account', 'company')
        if params.get('company_id'):
            qs = qs.filter(company__id=params['company_id'])
        if params.get('is_active') is not None:
            qs = qs.filter(is_active=str(params['is_active']).lower() == 'true')
        return qs

    def unregistered_accounts(self, params):
        """Accounts holding inventory value that the registry does not yet cover."""
        from accounting.models import Account

        company_id = self._company_id(params)
        ids = self._registry.unregistered_account_ids(company_id)
        return list(Account.objects.filter(id__in=ids).values('id', 'code', 'name'))

    def seed_control_accounts(self, data):
        try:
            company = CompanyModelSnapShot.objects.filter(id=data.get('company_id')).first()
            if not company:
                raise ValidationError('Company not found.')
            result = self._registry.seed(
                company, employee=self._get_employee(),
                dry_run=str(data.get('dry_run', 'false')).lower() == 'true',
            )
            return Response({'data': result}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('seed control accounts failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    def upsert_control_account(self, data, instance=None):
        try:
            serializer = InventoryControlAccountSerializer(
                instance, data=data, partial=instance is not None)
            serializer.is_valid(raise_exception=True)
            employee = self._get_employee()
            if instance is None:
                obj = serializer.save(created_by=employee, last_updated_by=employee)
                status = STATUS.HTTP_201_CREATED
            else:
                obj = serializer.save(last_updated_by=employee)
                status = STATUS.HTTP_200_OK
            return Response(
                {'data': InventoryControlAccountSerializer(obj).data}, status=status,
            )
        except Exception as e:
            logger.error('control account save failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
