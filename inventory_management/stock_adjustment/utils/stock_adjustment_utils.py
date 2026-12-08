"""
Stock Adjustment Utils
======================
Request-scoped CRUD + lifecycle utility class for StockAdjustment.
Follows the GRNUtils / MaterialIssueUtils pattern.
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
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.company_scope import company_of_warehouse, document_company
from system_manager.error_flattener import flatten_error

from inventory_management.stock_adjustment.models import (
    StockAdjustment, StockAdjustmentLineItem, StockAdjustmentStatus, AdjustmentDirection,
    StockAdjustmentReason, LOSS_REASONS, GAIN_REASONS,
    PhysicalCount
)
from inventory_management.warehouse_management.models import BinLocation
from inventory_management.stock_adjustment.utils.stock_adjustment_service import (
    StockAdjustmentService,
)
from inventory_management.models import Item,UnitOfMeasure,Batch
from inventory_management.stock_management.utils.uom_resolver import resolve_line_quantity
from inventory_management.stock_management.utils.bin_resolver import resolve_bin
from inventory_management.stock_management.utils.batch_service import resolve_line_batch
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from inventory_management.stock_adjustment.serializers.stock_adjustment_serializers import (
                StockAdjustmentDetailSerializer,StockAdjustmentLineSerializer
            )
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.pagination_utils import Pagination
from inventory_management.stock_adjustment.utils.available_stock import (
    available_items, unavailable_items_error,
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_EDITABLE_STATUSES = {StockAdjustmentStatus.DRAFT}


class StockAdjustmentUtils:

    def __init__(self, request):
        self.request = request
        self._service = StockAdjustmentService()
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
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

    def _utility_information(self):
        from inventory_management.warehouse_management.models import Warehouse
        from cost_center.models import CostCenter
        info = {
            'companies': CompanyModelSnapshotListSerializer(self.user_companies,many=True).data,
            'stock_adjustment_status': dict(StockAdjustmentStatus.choices),
            'adjustment_direction': dict(AdjustmentDirection.choices),
            'stock_adjustment_reason': dict(StockAdjustmentReason.choices),
            # Direction constraints the UI can enforce before the API does.
            'loss_reasons': sorted(str(r) for r in LOSS_REASONS),
            'gain_reasons': sorted(str(r) for r in GAIN_REASONS),
        }
        company_id = self.request.query_params.get('company_id')
        warehouse_id = self.request.query_params.get('warehouse_id')
        item_id = self.request.query_params.get('item_id')
        if company_id:
            info['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id)
                               .values('id','symbol','name'))
            info['items'] = list(Item.objects.filter(sub_category__category__company__id=company_id)
                                 .values('id','sku','name'))
            info['warehouses'] = list(Warehouse.objects.filter(
                project__project_type__company__id=company_id,
                project__project_location__in=self.user_locations).values('id', 'code', 'name'))
            info['cost_centers'] = list(CostCenter.objects.filter(
                cost_center_project__project_type__company__id=company_id,
                cost_center_project__project_location__in=self.user_locations
            ).values('id', 'cost_center_name'))
            if warehouse_id:
                info['bin_location'] = list(BinLocation.objects.filter(warehouse__project__project_type__company__id=company_id,
                                                                       warehouse__project__project_location__in=self.user_locations,
                                                                       warehouse__id=warehouse_id).values('id','code','name'))
                info['physical_count'] = list(PhysicalCount.objects.filter(company__id=company_id,
                                                                           warehouse__project__project_location__in=self.user_locations,
                                                                           warehouse__id=warehouse_id).values('id','count_no'))
                # Only items in stock in the warehouse can be adjusted.
                info['available_items'] = available_items(warehouse_id)
            if item_id:
                info['batch'] = list(Batch.objects.filter(company__id=company_id,item__id=item_id)
                                     .values('id','batch_number'))
        return info

    def fetch_adjustments(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        qs = StockAdjustment.objects.select_related(
            'company', 'warehouse', 'cost_center', 'created_by',
        ).filter(company__id=company_id).order_by('-created_at')
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('date_from'):
            qs = qs.filter(adjustment_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(adjustment_date__lte=params['date_to'])
        if params.get('is_reversed') is not None:
            qs = qs.filter(is_reversed=params['is_reversed'])
        if params.get('reason_code'):
            # Accepts a single code or a comma-separated list (multi-select filters).
            codes = [c.strip() for c in str(params['reason_code']).split(',') if c.strip()]
            if codes:
                qs = qs.filter(reason_code__in=codes)
        if params.get('is_loss') is not None:
            qs = (qs.filter(reason_code__in=LOSS_REASONS) if params['is_loss']
                  else qs.exclude(reason_code__in=LOSS_REASONS))
        if params.get('search'):
            qs = qs.filter(Q(adjustment_no__icontains=params['search']) |
                           Q(status__icontains=params['search']))
        return qs

    def get_adjustment(self, pk):
        try:
            return StockAdjustment.objects.select_related(
                'company', 'warehouse', 'cost_center', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by', 'journal_entry', 'physical_count',
            ).prefetch_related('line_items__item').get(pk=pk), None
        except StockAdjustment.DoesNotExist:
            return None, 'Stock Adjustment not found.'

    def get_line(self, adjustment, line_id):
        try:
            return adjustment.line_items.select_related('item').get(pk=line_id), None
        except StockAdjustmentLineItem.DoesNotExist:
            return None, 'Stock Adjustment line item not found.'

    @transaction.atomic
    def create_adjustment(self, payload):
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.models import Item

        employee = self._get_employee()
        reason_code = payload.get('reason_code')
        if not reason_code:
            return Response({'error': 'reason_code is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        if reason_code not in StockAdjustmentReason.values:
            return Response({'error': f'Unknown reason_code "{reason_code}".'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            warehouse = Warehouse.objects.get(pk=payload['warehouse_id'])
            company = document_company(self.request, company_of_warehouse(warehouse))
            items = [Item.objects.get(pk=ld['item_id']) for ld in payload.get('lines', [])]
            stock_error = unavailable_items_error(warehouse, items)
            if stock_error:
                return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)

            adjustment = StockAdjustment(
                company=company,
                warehouse=warehouse,
                cost_center_id=payload.get('cost_center_id'),
                status=StockAdjustmentStatus.DRAFT,
                adjustment_date=payload.get('adjustment_date') or timezone.now().date(),
                reason_code=reason_code,
                reason=payload['reason'],
                remarks=payload.get('remarks'),
                created_by=employee, last_updated_by=employee,
            )
            adjustment.save()
            for idx, (ld, item) in enumerate(zip(payload.get('lines', []), items), start=1):
                base_qty, entered_qty, entered_uom = resolve_line_quantity(item, ld)
                StockAdjustmentLineItem(
                    stock_adjustment=adjustment, line_no=idx,
                    item=item,
                    direction=ld['direction'],
                    quantity=base_qty,
                    entered_quantity=entered_qty,
                    entered_uom=entered_uom,
                    bin=resolve_bin(adjustment.warehouse, ld.get('bin_id')),
                    batch=resolve_line_batch(item, ld),
                    unit_cost=Decimal(str(ld.get('unit_cost', 0))),
                    remarks=ld.get('remarks'),
                    created_by=employee, last_updated_by=employee,
                ).save()
            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=adjustment,
                                       operation='Stock Adjustment created (DRAFT)')
            return Response({'message': f'Stock Adjustment {adjustment.adjustment_no} created.',
                             'data': StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_adjustment(self, adjustment, payload):
        if adjustment.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT adjustments can be updated.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data
        employee = self._get_employee()
        if 'reason_code' in payload and payload['reason_code'] not in StockAdjustmentReason.values:
            return Response({'error': f'Unknown reason_code "{payload["reason_code"]}".'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        for field in ('adjustment_date', 'reason_code', 'reason', 'remarks'):
            if field in payload:
                setattr(adjustment, field, payload[field])
        if 'cost_center_id' in payload:
            adjustment.cost_center_id = payload['cost_center_id']
        if 'warehouse_id' in payload:
            adjustment.warehouse_id = payload['warehouse_id']
            if str(adjustment.warehouse_id) != str(old_data.get('warehouse')):
                from inventory_management.warehouse_management.models import Warehouse
                warehouse = Warehouse.objects.filter(pk=adjustment.warehouse_id).first()
                stock_error = unavailable_items_error(
                    warehouse, [line.item for line in adjustment.line_items.select_related('item')])
                if stock_error:
                    return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)
                try:
                    owner = company_of_warehouse(warehouse)
                    if owner:   # a store nobody owns leaves the company as it was
                        adjustment.company = document_company(self.request, owner)
                except ValidationError as e:
                    return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        adjustment.last_updated_by = employee
        try:
            adjustment.save()
            new_data = StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=adjustment,
                changes=changes
            )
            return Response({'message': 'Stock Adjustment updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_adjustment(self, adjustment):
        if adjustment.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT adjustments can be deleted.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=adjustment
        )
        adjustment.delete()
        return Response({'message': 'Stock Adjustment deleted.'}, status=STATUS.HTTP_200_OK)
    
    @transaction.atomic
    def fetch_line_item(self, adjustment_pk):
        try:
            adjustment = StockAdjustment.objects.get(pk=adjustment_pk)
            search = self.request.query_params.get('search')
            queryset = StockAdjustmentLineItem.objects.filter(stock_adjustment=adjustment).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(line_no__icontains=search)|
                    Q(item__sku__icontains=search)|
                    Q(item__name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = StockAdjustmentLineSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    @transaction.atomic
    def add_line_item(self, adjustment, payload):
        from inventory_management.models import Item
        if adjustment.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be added to DRAFT adjustments.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            next_no = (adjustment.line_items.count() or 0) + 1
            item = Item.objects.get(pk=payload['item_id'])
            stock_error = unavailable_items_error(adjustment.warehouse, [item])
            if stock_error:
                return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, payload)
            line_item = StockAdjustmentLineItem(
                stock_adjustment=adjustment, line_no=next_no,
                item=item,
                direction=payload['direction'],
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                bin=resolve_bin(adjustment.warehouse, payload.get('bin_id')),
                batch=resolve_line_batch(item, payload),
                unit_cost=Decimal(str(payload.get('unit_cost', 0))),
                remarks=payload.get('remarks'),
                created_by=employee, last_updated_by=employee,
            )
            line_item.save()
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=line_item
            )
            return Response({'message': 'Line item added.'}, status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_line_item(self, adjustment, line, payload):
        if adjustment.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be updated on DRAFT adjustments.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = StockAdjustmentLineSerializer(line).data
        employee = self._get_employee()
        for f in ('direction', 'remarks'):
            if f in payload:
                setattr(line, f, payload[f])
        if any(k in payload for k in ('quantity', 'entered_quantity', 'entered_uom_id', 'entered_uom')):
            base_qty, entered_qty, entered_uom = resolve_line_quantity(line.item, payload)
            line.quantity = base_qty
            line.entered_quantity = entered_qty
            line.entered_uom = entered_uom
        if 'bin_id' in payload:
            line.bin = resolve_bin(adjustment.warehouse, payload.get('bin_id'))
        if 'unit_cost' in payload:
            line.unit_cost = Decimal(str(payload['unit_cost']))
        line.last_updated_by = employee
        try:
            line.save()
            new_data = StockAdjustmentLineSerializer(line).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=line,
                changes=changes
            )
            return Response({'message': 'Line item updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_line_item(self, adjustment, line):
        if adjustment.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be deleted from DRAFT adjustments.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=line
        )
        line.delete()
        return Response({'message': 'Line item removed.'}, status=STATUS.HTTP_200_OK)

    @transaction.atomic
    def submit_for_approval(self, adjustment):
        employee = self._get_employee()
        # Drafts saved before the guard, or whose stock has since run out.
        stock_error = unavailable_items_error(
            adjustment.warehouse, [line.item for line in adjustment.line_items.select_related('item')])
        if stock_error:
            return Response({'error': stock_error}, status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            self._service.submit_for_approval(adjustment, employee)
            return Response({'message': f'Stock Adjustment {adjustment.adjustment_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, adjustment, payload):
        rejectable = {StockAdjustmentStatus.DRAFT, StockAdjustmentStatus.PENDING_APPROVAL}
        if adjustment.status not in rejectable:
            return Response({'error': f'Stock Adjustment cannot be rejected from status: '
                                      f'{adjustment.get_status_display()}.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        StockAdjustment.objects.filter(pk=adjustment.pk).update(
            status=StockAdjustmentStatus.REJECTED, rejected_by=employee,
            rejected_at=timezone.now(), rejection_reason=reason, last_updated_by=employee,
        )
        return Response({'message': f'Stock Adjustment {adjustment.adjustment_no} rejected.'})

    @transaction.atomic
    def reverse(self, adjustment, payload):
        reason = (payload.get('reversal_reason') or '').strip()
        if not reason:
            return Response({'error': 'reversal_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            old_data = StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data
            self._service.reverse(adjustment, reversed_by=employee, reason=reason)
            adjustment.refresh_from_db()
            new_data = StockAdjustmentDetailSerializer(adjustment,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=adjustment,
                changes=changes
            )
            return Response({'message': f'Stock Adjustment {adjustment.adjustment_no} reversed.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('reverse failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
