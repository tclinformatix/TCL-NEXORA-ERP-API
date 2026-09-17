"""
Opening Stock Utils
===================
Request-scoped CRUD + lifecycle utility class for OpeningStock.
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
from inventory_management.opening_stock.serializers.opening_stock_serializers import OpeningStockLineSerializer
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from inventory_management.opening_stock.models import (
    OpeningStock, OpeningStockLineItem, OpeningStockStatus,
)
from inventory_management.opening_stock.utils.opening_stock_service import OpeningStockService
from inventory_management.stock_management.utils.uom_resolver import resolve_line_quantity
from inventory_management.stock_management.utils.bin_resolver import resolve_bin
from inventory_management.stock_management.utils.batch_service import resolve_line_batch
from inventory_management.stock_management.utils.serial_service import validate_line_serials
from snapshot.serializers import CompanyModelSnapshotListSerializer
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.pagination_utils import Pagination
from inventory_management.warehouse_management.models import Warehouse, BinLocation
from accounting.models import Account,CompanyAccountingConfig
from cost_center.models import CostCenter
from project_management.models import Project
from inventory_management.models import Item, UnitOfMeasure, Batch
from inventory_management.opening_stock.serializers.opening_stock_serializers import (
    OpeningStockDetailSerializer
)

logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_EDITABLE_STATUSES = {OpeningStockStatus.DRAFT}


class OpeningStockUtils:

    def __init__(self, request):
        self.request = request
        self._service = OpeningStockService()
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_location,self.user_locations = self.user_access_service_utils.get_user_location()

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

    def _utility_information(self):
        info = {'opening_stock_status': dict(OpeningStockStatus.choices),
                'companies':CompanyModelSnapshotListSerializer(self.user_companies,many=True).data}
        
        company_id = self.request.query_params.get('company_id')
        project_code = self.request.query_params.get('project_code')
        ware_house_id = self.request.query_params.get('warehouse_id')
        item_id = self.request.query_params.get('item_id')
        if company_id:
            info['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id).values('id', 'symbol', 'name'))
            info['item'] = list(Item.objects.filter(company__id=company_id).values('id', 'sku', 'name','base_uom__id'))
            # Cost center is an independent GL-tagging field on the opening entry — it does
            # not gate which warehouses are selectable (that's driven by project below).
            info['cost_centers'] = list(CostCenter.objects.filter(
                company__id=company_id
            ).values('id', 'cost_center_name'))
            info['projects'] = list(Project.objects.filter(
                project_type__company__id=company_id,
                project_location__in=self.user_locations
            ).values('project_code', 'project_name'))
            info['accounts'] = self._get_account_list(company_id)
            if project_code:
                info['warehouses'] = list(Warehouse.objects.filter(
                    project__project_type__company__id=company_id,
                    project__project_location__in=self.user_locations,
                    project__project_code=project_code
                ).values('id', 'code', 'name'))
            if ware_house_id:
                info['bins'] = list(BinLocation.objects.filter(
                        warehouse__id=ware_house_id,
                        warehouse__project__project_type__company__id=company_id,
                        warehouse__project__project_location__in=self.user_locations
                    ).values('id', 'code', 'name'))
            if item_id:
                info['batch'] = list(Batch.objects.filter(
                        item__id=item_id,
                        company__id=company_id
                    ).values('id', 'batch_number'))
            
        return info
    
    def _get_account_list(self,company_id):
        try:
            config = CompanyAccountingConfig.objects.filter(company__id=company_id).first()
            if config:
                if config.coa_type == 'SINGLE':
                    return list(Account.objects.filter(company__id=company_id,coa_entity_type='').values('id','code','name'))
                else:
                    return list(Account.objects.filter(company__id=company_id).values('id','code','name'))
            else:
                return [{'id':'-1','code':'N/A','name':'No Accounting Configuration Set'}]
        except Exception:
            raise

    def fetch_openings(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        qs = OpeningStock.objects.select_related(
            'company', 'warehouse', 'cost_center', 'equity_account', 'created_by',
        ).filter(company__id=company_id,
                 warehouse__project__project_location__in=self.user_locations).order_by('-created_at')
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('project'):
            qs = qs.filter(warehouse__project__project_code=params['project'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('is_reversed') is not None:
            qs = qs.filter(is_reversed=params['is_reversed'])
        if params.get('search'):
            qs = qs.filter(Q(opening_no__icontains=params['search']))
        return qs

    def get_opening(self, pk):
        try:
            return OpeningStock.objects.select_related(
                'company', 'warehouse', 'cost_center', 'equity_account',
                'approved_by', 'rejected_by', 'created_by', 'last_updated_by', 'journal_entry',
            ).prefetch_related('line_items__item').get(pk=pk), None
        except OpeningStock.DoesNotExist:
            return None, 'Opening Stock not found.'

    def get_line(self, opening, line_id):
        try:
            return opening.line_items.select_related('item').get(pk=line_id), None
        except OpeningStockLineItem.DoesNotExist:
            return None, 'Opening Stock line item not found.'

    @transaction.atomic
    def create_opening(self, payload):
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.models import Item

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            opening = OpeningStock(
                company=company,
                warehouse=Warehouse.objects.get(pk=payload['warehouse_id']),
                cost_center_id=payload.get('cost_center_id'),
                equity_account_id=payload.get('equity_account_id'),
                status=OpeningStockStatus.DRAFT,
                opening_date=payload.get('opening_date') or timezone.now().date(),
                remarks=payload.get('remarks'),
                created_by=employee, last_updated_by=employee,
            )
            opening.save()
            for idx, ld in enumerate(payload.get('lines', []), start=1):
                item = Item.objects.get(pk=ld['item_id'])
                base_qty, entered_qty, entered_uom = resolve_line_quantity(item, ld)
                OpeningStockLineItem(
                    opening_stock=opening, line_no=idx,
                    item=item,
                    quantity=base_qty,
                    entered_quantity=entered_qty,
                    entered_uom=entered_uom,
                    bin=resolve_bin(opening.warehouse, ld.get('bin_id')),
                    batch=resolve_line_batch(item, ld),
                    serial_numbers=validate_line_serials(item, base_qty, ld.get('serial_numbers')),
                    unit_cost=Decimal(str(ld.get('unit_cost', 0))),
                    remarks=ld.get('remarks'),
                    created_by=employee, last_updated_by=employee,
                ).save()
            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=opening,
                                       operation='Opening Stock created (DRAFT)')
            from inventory_management.opening_stock.serializers.opening_stock_serializers import (
                OpeningStockDetailSerializer,
            )
            return Response({'message': f'Opening Stock {opening.opening_no} created.',
                             'data': OpeningStockDetailSerializer(opening, context={'request': self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_opening(self, opening, payload):
        if opening.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT opening stock can be updated.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = OpeningStockDetailSerializer(opening, context={'request': self.request}).data
        employee = self._get_employee()
        for field in ('opening_date', 'remarks'):
            if field in payload:
                setattr(opening, field, payload[field])
        for fk in ('cost_center_id', 'equity_account_id', 'warehouse_id'):
            if fk in payload:
                setattr(opening, fk, payload[fk])
        opening.last_updated_by = employee
        try:
            opening.save()
            new_data = OpeningStockDetailSerializer(opening, context={'request': self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=opening,
                changes=changes
            )
            return Response({'message': 'Opening Stock updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_opening(self, opening):
        if opening.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT opening stock can be deleted.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=opening
        )
        opening.delete()
        return Response({'message': 'Opening Stock deleted.'}, status=STATUS.HTTP_200_OK)
    
    @transaction.atomic
    def fetch_line_item(self, opening_stock_pk):
        try:
            opening = OpeningStock.objects.get(pk=opening_stock_pk)
            search = self.request.query_params.get('search')
            queryset = OpeningStockLineItem.objects.filter(opening_stock=opening).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(line_no__icontains=search)|
                    Q(item__sku__icontains=search)|
                    Q(item__name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = OpeningStockLineSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    @transaction.atomic
    def add_line_item(self, opening, payload):
        from inventory_management.models import Item
        if opening.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be added to DRAFT opening stock.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            next_no = (opening.line_items.count() or 0) + 1
            item = Item.objects.get(pk=payload['item_id'])
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, payload)
            line_item = OpeningStockLineItem(
                opening_stock=opening, line_no=next_no,
                item=item,
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                bin=resolve_bin(opening.warehouse, payload.get('bin_id')),
                batch=resolve_line_batch(item, payload),
                serial_numbers=validate_line_serials(item, base_qty, payload.get('serial_numbers')),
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
    def update_line_item(self, opening, line, payload):
        if opening.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be updated on DRAFT opening stock.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = OpeningStockLineSerializer(line).data
        employee = self._get_employee()
        if any(k in payload for k in ('quantity', 'entered_quantity', 'entered_uom_id', 'entered_uom')):
            base_qty, entered_qty, entered_uom = resolve_line_quantity(line.item, payload)
            line.quantity = base_qty
            line.entered_quantity = entered_qty
            line.entered_uom = entered_uom
        if 'bin_id' in payload:
            line.bin = resolve_bin(opening.warehouse, payload.get('bin_id'))
        if 'unit_cost' in payload:
            line.unit_cost = Decimal(str(payload['unit_cost']))
        if 'remarks' in payload:
            line.remarks = payload['remarks']
        line.last_updated_by = employee
        try:
            line.save()
            new_data = OpeningStockLineSerializer(line).data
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
    def delete_line_item(self, opening, line):
        if opening.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be deleted from DRAFT opening stock.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=line
        )
        line.delete()
        return Response({'message': 'Line item removed.'}, status=STATUS.HTTP_200_OK)

    @transaction.atomic
    def submit_for_approval(self, opening):
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(opening, employee)
            return Response({'message': f'Opening Stock {opening.opening_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, opening, payload):
        rejectable = {OpeningStockStatus.DRAFT, OpeningStockStatus.PENDING_APPROVAL}
        if opening.status not in rejectable:
            return Response({'error': f'Opening Stock cannot be rejected from status: '
                                      f'{opening.get_status_display()}.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        OpeningStock.objects.filter(pk=opening.pk).update(
            status=OpeningStockStatus.REJECTED, rejected_by=employee,
            rejected_at=timezone.now(), rejection_reason=reason, last_updated_by=employee)
        return Response({'message': f'Opening Stock {opening.opening_no} rejected.'})

    @transaction.atomic
    def reverse(self, opening, payload):
        reason = (payload.get('reversal_reason') or '').strip()
        if not reason:
            return Response({'error': 'reversal_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            old_data = OpeningStockDetailSerializer(opening, context={'request': self.request}).data
            self._service.reverse(opening, reversed_by=employee, reason=reason)
            opening.refresh_from_db()
            new_data = OpeningStockDetailSerializer(opening, context={'request': self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=opening,
                changes=changes
            )
            return Response({'message': f'Opening Stock {opening.opening_no} reversed.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('reverse failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
