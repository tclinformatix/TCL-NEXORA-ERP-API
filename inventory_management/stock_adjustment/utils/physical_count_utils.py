"""
Physical Count Utils
====================
Request-scoped CRUD for PhysicalCount plus two actions:
  snapshot      → fill system_quantity from current AVAILABLE balances; compute variance
  generate-adjustment → spawn a DRAFT StockAdjustment for non-zero variances

The count moves no stock; the spawned StockAdjustment does (after its own approval).
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.core.exceptions import ValidationError
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from inventory_management.stock_management.models import WarehouseStockBalance, StockStatus
from inventory_management.stock_adjustment.models import (
    PhysicalCount, PhysicalCountLineItem,
    StockAdjustment, StockAdjustmentLineItem, StockAdjustmentStatus, AdjustmentDirection,
    StockAdjustmentReason,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from audit.mixins import AuditLogMixin
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.warehouse_management.models import Warehouse,CostCenter
from inventory_management.models import Item
from ..serializers.physical_count_serializers import PhysicalCountLineSerializer,PhysicalCountDetailSerializer
from inventory_management.stock_adjustment.utils.available_stock import (
    available_items, unavailable_items_error,
)
from inventory_management.stock_adjustment.serializers.stock_adjustment_serializers import StockAdjustmentDetailSerializer,StockAdjustmentLineSerializer

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')


class PhysicalCountUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_location, self.user_locations = self.user_access_service_utils.get_user_location()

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

    def _get_company(self, employee):
        if employee and employee.company_reference_id:
            return CompanyModelSnapShot.objects.filter(
                reference_id=employee.company_reference_id).first()
        return None
    
    def utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            warehouse_id = self.request.query_params.get('warehouse_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            information['physical_count_status'] = dict(PhysicalCount.STATUS)
            if company_id:
                information['warehouses'] = list(Warehouse.objects.filter(
                    project__project_type__company__id=company_id,
                    project__project_location__in=self.user_locations).values('id', 'code', 'name'))
                information['items'] = list(Item.objects.filter(sub_category__category__company__id=company_id)
                                 .values('id','sku','name'))
                information['cost_center'] = list(CostCenter.objects.filter(company__id=company_id,
                                                                            cost_center_project__project_location__in=self.user_locations).values('id','cost_center_name'))
                if warehouse_id:
                    # Only items in stock in the warehouse can be counted.
                    information['available_items'] = available_items(warehouse_id)

            return information
        except Exception:
            raise

    def fetch_counts(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        qs = PhysicalCount.objects.select_related(
            'company', 'warehouse', 'counted_by',
        ).filter(company__id=company_id,
                 warehouse__project__project_location__in=self.user_locations).order_by('-created_at')
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('search'):
            qs = qs.filter(Q(count_no__icontains=params['search']))
        return qs

    def get_count(self, pk):
        try:
            return PhysicalCount.objects.select_related(
                'company', 'warehouse', 'counted_by',
            ).prefetch_related('line_items__item').get(pk=pk), None
        except PhysicalCount.DoesNotExist:
            return None, 'Physical Count not found.'

    @transaction.atomic
    def create_count(self, payload):
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.models import Item

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            warehouse = Warehouse.objects.get(pk=payload['warehouse_id'])
            items = [Item.objects.get(pk=ld['item_id']) for ld in payload.get('lines', [])]
            stock_error = unavailable_items_error(warehouse, items)
            if stock_error:
                return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)

            count = PhysicalCount(
                company=company,
                warehouse=warehouse,
                count_date=payload.get('count_date') or timezone.now().date(),
                counted_by=employee, remarks=payload.get('remarks'),
                created_by=employee, last_updated_by=employee,
            )
            count.save()
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=count
            )
            for idx, (ld, item) in enumerate(zip(payload.get('lines', []), items), start=1):
                l = PhysicalCountLineItem(
                    physical_count=count, line_no=idx,
                    item=item,
                    counted_quantity=Decimal(str(ld.get('counted_quantity', 0))),
                    remarks=ld.get('remarks'),
                )
                l.save()
                self.audit_logger.log_action(
                    request=self.request,
                    action='CREATE',
                    instance=l
                )
            self._snapshot(count)
            from inventory_management.stock_adjustment.serializers.physical_count_serializers import (
                PhysicalCountDetailSerializer,
            )
            return Response({'message': f'Physical Count {count.count_no} created.',
                             'data': PhysicalCountDetailSerializer(count).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def snapshot(self, count):
        """Re-snapshot system quantities and recompute variances."""
        self._snapshot(count)
        return Response({'message': f'System quantities snapshotted for {count.count_no}.'})

    def _snapshot(self, count):
        balances = {
            b.item_id: b.quantity for b in WarehouseStockBalance.objects.filter(
                warehouse=count.warehouse, stock_status=StockStatus.AVAILABLE,
            )
        }
        old_data = PhysicalCountDetailSerializer(count).data
        for line in count.line_items.all():
            old_data = PhysicalCountLineSerializer(line).data
            system_qty = balances.get(line.item_id, _ZERO)
            line.system_quantity = system_qty
            line.variance = (line.counted_quantity or _ZERO) - system_qty
            line.save(update_fields=['system_quantity', 'variance'])
            new_data = PhysicalCountLineSerializer(line).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=line,
                changes=changes
            )
        PhysicalCount.objects.filter(pk=count.pk).update(status='COUNTED')
        count.refresh_from_db()
        new_data = PhysicalCountDetailSerializer(count).data
        changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=count,
            changes=changes
        )

    @transaction.atomic
    def generate_adjustment(self, count, payload):
        """Spawn a DRAFT StockAdjustment for the non-zero variances of this count."""
        old_data = PhysicalCountDetailSerializer(count).data
        if count.status == 'ADJUSTED':
            return Response({'error': 'An adjustment has already been generated for this count.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        variance_lines = [l for l in count.line_items.select_related('item').all()
                          if (l.variance or _ZERO) != _ZERO]
        if not variance_lines:
            return Response({'error': 'No variances to adjust.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        # Counts saved before the create-time guard may still name items with no stock.
        stock_error = unavailable_items_error(count.warehouse, [l.item for l in variance_lines])
        if stock_error:
            return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Current AVAILABLE avg cost per item (to value write-ons)
        avg_costs = {
            b.item_id: (b.average_unit_cost or _ZERO)
            for b in WarehouseStockBalance.objects.filter(
                warehouse=count.warehouse, stock_status=StockStatus.AVAILABLE,
            )
        }
        missing_cost = [l.item.name for l in variance_lines
                        if l.variance > _ZERO and (avg_costs.get(l.item_id, _ZERO) <= _ZERO)]
        if missing_cost:
            return Response(
                {'error': 'These items have a positive variance but no known cost — create the '
                          'adjustment manually and enter unit costs: ' + ', '.join(missing_cost)},
                status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            adjustment = StockAdjustment(
                company=count.company, warehouse=count.warehouse,
                cost_center_id=payload.get('cost_center_id'),
                physical_count=count, status=StockAdjustmentStatus.DRAFT,
                adjustment_date=payload.get('adjustment_date') or timezone.now().date(),
                reason_code=StockAdjustmentReason.COUNT_VARIANCE,
                reason=f'Physical count variance — {count.count_no}',
                created_by=employee, last_updated_by=employee,
            )
            adjustment.save()
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=adjustment
            )
            for idx, l in enumerate(variance_lines, start=1):
                is_in = l.variance > _ZERO
                s = StockAdjustmentLineItem(
                    stock_adjustment=adjustment, line_no=idx, item=l.item,
                    direction=AdjustmentDirection.IN if is_in else AdjustmentDirection.OUT,
                    quantity=abs(l.variance),
                    unit_cost=avg_costs.get(l.item_id, _ZERO) if is_in else _ZERO,
                    remarks=f'Count {count.count_no} line {l.line_no}',
                    created_by=employee, last_updated_by=employee,
                )
                s.save()
                self.audit_logger.log_action(
                    request=self.request,
                    action='CREATE',
                    instance=s
                )
            PhysicalCount.objects.filter(pk=count.pk).update(status='ADJUSTED')
            count.refresh_from_db()
            new_data = PhysicalCountDetailSerializer(count).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=count,
                changes=changes
            )
            from inventory_management.stock_adjustment.serializers.stock_adjustment_serializers import (
                StockAdjustmentDetailSerializer,
            )
            return Response({'message': f'Draft adjustment {adjustment.adjustment_no} generated.',
                             'data': StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
