"""
Stock Transfer Utils
====================
Request-scoped CRUD + lifecycle utility class for StockTransfer.
Follows the same pattern as GRNUtils / MaterialIssueUtils.
"""

import logging
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.core.exceptions import ValidationError
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from system_manager.error_flattener import flatten_error

from inventory_management.stock_transfer.models import (
    StockTransfer, StockTransferLineItem, StockTransferStatus,
)
from inventory_management.stock_transfer.utils.stock_transfer_service import (
    StockTransferService,
)
from inventory_management.stock_management.utils.uom_resolver import resolve_line_quantity
from inventory_management.stock_management.utils.bin_resolver import resolve_bin
from inventory_management.stock_management.utils.batch_service import resolve_line_batch
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.serializers import CompanyModelSnapshotListSerializer
from inventory_management.stock_transfer.serializers.stock_transfer_serializers import (
                StockTransferDetailSerializer,StockTransferLineSerializer
            )
from inventory_management.models import Item, UnitOfMeasure,Batch
from inventory_management.warehouse_management.models import BinLocation
from system_manager.utils.pagination_utils import Pagination
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')
_EDITABLE_STATUSES = {StockTransferStatus.DRAFT}


class StockTransferUtils:

    def __init__(self, request):
        self.request = request
        self._service = StockTransferService()
        self.audit_logger = AuditLogMixin()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_employee(self):
        try:
            user_data = UserHandler(self.request).prepare_user_data(self.request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                return EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def _get_company(self, employee):
        if employee and employee.company_reference_id:
            return CompanyModelSnapShot.objects.filter(
                reference_id=employee.company_reference_id
            ).first()
        return None

    def _utility_information(self):
        from inventory_management.warehouse_management.models import Warehouse
        information = {'stock_transfer_status': dict(StockTransferStatus.choices)}
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data

        company_id = self.request.query_params.get('company_id')
        warehouse_id = self.request.query_params.get('warehouse_id')
        item_id = self.request.query_params.get('item_id')
        if company_id:
            information['warehouses'] = list(
                Warehouse.objects.filter(
                    project__project_type__company__id=company_id
                ).values('id', 'code', 'name')
            )
            if warehouse_id:
                # Scope the item picker to what is actually on hand in the SOURCE warehouse:
                # only items with AVAILABLE stock qty>0, each carrying available-to-promise
                # (Σqty − Σreserved) and the item base UoM — the ledger unit a transfer moves
                # in. Without a warehouse the header modal doesn't use items, so keep the
                # cheap company-wide list.
                information['items'] = self._source_warehouse_items(warehouse_id)
            else:
                information['items'] = list(
                    Item.objects.filter(sub_category__category__company__id=company_id)
                    .values('id', 'sku', 'name')
                )
            information['uom'] = list(UnitOfMeasure.objects.filter(company__id=company_id).values('id','symbol','name'))
            if warehouse_id:
                information['bin_location'] = list(BinLocation.objects.filter(warehouse__project__project_type__company__id=company_id,
                                                                              warehouse__id=warehouse_id).values('id','code','name'))
            if item_id:
                information['batch'] = list(Batch.objects.filter(company__id=company_id,item__id=item_id).values('id','batch_number'))

        return information

    def _source_warehouse_items(self, warehouse_id):
        """
        Items with AVAILABLE stock (qty>0) in the source warehouse, each with its
        available-to-promise and base UoM. Mirrors material_issue's warehouse-scoped item
        lookup so a transfer can only pick from what the source warehouse actually holds.
        """
        from inventory_management.stock_management.models import WarehouseStockBalance

        atp_by_item = {}
        rows = (
            WarehouseStockBalance.objects
            .filter(warehouse_id=warehouse_id, stock_status='AVAILABLE', quantity__gt=0)
            .values('item_id')
            .annotate(qty=Sum('quantity'), reserved=Sum('reserved_quantity'))
        )
        for r in rows:
            atp = (r['qty'] or _ZERO) - (r['reserved'] or _ZERO)
            if atp > _ZERO:
                atp_by_item[r['item_id']] = atp
        if not atp_by_item:
            return []

        items = (
            Item.objects
            .filter(pk__in=atp_by_item.keys())
            .values('id', 'sku', 'name', 'base_uom_id', 'base_uom__symbol')
        )
        return [
            {
                'id': it['id'], 'sku': it['sku'], 'name': it['name'],
                'available_to_promise': atp_by_item.get(it['id'], _ZERO),
                'base_uom_id': it['base_uom_id'],
                'base_uom_symbol': it['base_uom__symbol'],
            }
            for it in items
        ]

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_transfers(self, params):
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError('Company ID is required')
        qs = StockTransfer.objects.select_related(
            'company', 'source_warehouse', 'destination_warehouse', 'transferred_by',
        ).filter(company__id=company_id).order_by('-created_at')
        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('source_warehouse'):
            qs = qs.filter(source_warehouse_id=params['source_warehouse'])
        if params.get('destination_warehouse'):
            qs = qs.filter(destination_warehouse_id=params['destination_warehouse'])
        if params.get('date_from'):
            qs = qs.filter(transfer_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(transfer_date__lte=params['date_to'])
        if params.get('is_reversed') is not None:
            qs = qs.filter(is_reversed=params['is_reversed'])
        if params.get('search'):
            qs = qs.filter(Q(transfer_no__icontains=params['search']) |
                           Q(status__icontains=params['search']))
        return qs

    def get_transfer(self, pk):
        try:
            return StockTransfer.objects.select_related(
                'company', 'source_warehouse', 'destination_warehouse', 'transferred_by',
                'approved_by', 'rejected_by', 'created_by', 'last_updated_by',
            ).prefetch_related('line_items__item').get(pk=pk), None
        except StockTransfer.DoesNotExist:
            return None, 'Stock Transfer not found.'

    def get_line(self, transfer, line_id):
        try:
            return transfer.line_items.select_related('item').get(pk=line_id), None
        except StockTransferLineItem.DoesNotExist:
            return None, 'Stock Transfer line item not found.'

    # ── Create / update ─────────────────────────────────────────────────────────

    @transaction.atomic
    def create_transfer(self, payload):
        from inventory_management.warehouse_management.models import Warehouse
        from inventory_management.models import Item

        employee = self._get_employee()
        company = self._get_company(employee)
        if not company:
            return Response({'error': 'Could not resolve company for the current user.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        try:
            transfer = StockTransfer(
                company=company,
                source_warehouse=Warehouse.objects.get(pk=payload['source_warehouse_id']),
                destination_warehouse=Warehouse.objects.get(pk=payload['destination_warehouse_id']),
                status=StockTransferStatus.DRAFT,
                transfer_date=payload.get('transfer_date') or timezone.now().date(),
                transferred_by=employee,
                reason=payload.get('reason'),
                remarks=payload.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            )
            transfer.save()

            for idx, ld in enumerate(payload.get('lines', []), start=1):
                item = Item.objects.get(pk=ld['item_id'])
                base_qty, entered_qty, entered_uom = resolve_line_quantity(item, ld)
                StockTransferLineItem(
                    stock_transfer=transfer,
                    line_no=idx,
                    item=item,
                    quantity=base_qty,
                    entered_quantity=entered_qty,
                    entered_uom=entered_uom,
                    source_bin=resolve_bin(transfer.source_warehouse, ld.get('source_bin_id')),
                    destination_bin=resolve_bin(transfer.destination_warehouse, ld.get('destination_bin_id')),
                    batch=resolve_line_batch(item, ld),
                    remarks=ld.get('remarks'),
                    created_by=employee,
                    last_updated_by=employee,
                ).save()

            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=transfer,
                                       operation='Stock Transfer created (DRAFT)')
            return Response({'message': f'Stock Transfer {transfer.transfer_no} created.',
                             'data': StockTransferDetailSerializer(transfer,context={'request':self.request}).data},
                            status=STATUS.HTTP_201_CREATED)
        except (ValidationError, KeyError) as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def update_transfer(self, transfer, payload):
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT stock transfers can be updated.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = StockTransferDetailSerializer(transfer,context={'request':self.request}).data
        employee = self._get_employee()
        for field in ('transfer_date', 'reason', 'remarks'):
            if field in payload:
                setattr(transfer, field, payload[field])
        if 'source_warehouse_id' in payload:
            transfer.source_warehouse_id = payload['source_warehouse_id']
        if 'destination_warehouse_id' in payload:
            transfer.destination_warehouse_id = payload['destination_warehouse_id']
        transfer.last_updated_by = employee
        try:
            transfer.save()
            new_data = StockTransferDetailSerializer(transfer,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=transfer,
                changes=changes
            )
            return Response({'message': 'Stock Transfer updated.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_transfer(self, transfer):
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Only DRAFT stock transfers can be deleted.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=transfer
        )
        transfer.delete()
        return Response({'message': 'Stock Transfer deleted.'}, status=STATUS.HTTP_200_OK)

    # ── Lines ─────────────────────────────────────────────────────────────────
    @transaction.atomic
    def fetch_line_item(self, transfer_pk):
        try:
            transfer = StockTransfer.objects.get(pk=transfer_pk)
            search = self.request.query_params.get('search')
            queryset = StockTransferLineItem.objects.filter(stock_transfer=transfer).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(line_no__icontains=search)|
                    Q(item__sku__icontains=search)|
                    Q(item__name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = StockTransferLineSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    def _assert_source_availability(self, transfer, item, base_qty, exclude_line=None):
        """
        Reject a transfer quantity that exceeds what the SOURCE warehouse holds AVAILABLE
        for the item (net of what other draft lines on this transfer already commit for the
        same item). Best-effort early feedback — the authoritative guard stays
        StockMovementService.apply_out at approval.
        """
        from inventory_management.stock_management.models import WarehouseStockBalance
        agg = (
            WarehouseStockBalance.objects
            .filter(warehouse=transfer.source_warehouse, item=item, stock_status='AVAILABLE')
            .aggregate(qty=Sum('quantity'), reserved=Sum('reserved_quantity'))
        )
        atp = (agg['qty'] or _ZERO) - (agg['reserved'] or _ZERO)
        sibling_qs = transfer.line_items.filter(item=item)
        if exclude_line is not None:
            sibling_qs = sibling_qs.exclude(pk=exclude_line.pk)
        committed = sibling_qs.aggregate(total=Sum('quantity'))['total'] or _ZERO
        headroom = atp - committed
        if (base_qty or _ZERO) > headroom:
            capped = headroom if headroom > _ZERO else _ZERO
            raise ValidationError(
                f'{getattr(item, "name", "Item")}: requested {base_qty} exceeds the '
                f'available quantity of {capped} in '
                f'{getattr(transfer.source_warehouse, "code", None) or "the source warehouse"}.'
            )

    @transaction.atomic
    def add_line_item(self, transfer, payload):
        from inventory_management.models import Item
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be added to DRAFT stock transfers.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            next_no = (transfer.line_items.count() or 0) + 1
            item = Item.objects.get(pk=payload['item_id'])
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, payload)
            self._assert_source_availability(transfer, item, base_qty)
            line_item = StockTransferLineItem(
                stock_transfer=transfer,
                line_no=next_no,
                item=item,
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                source_bin=resolve_bin(transfer.source_warehouse, payload.get('source_bin_id')),
                destination_bin=resolve_bin(transfer.destination_warehouse, payload.get('destination_bin_id')),
                batch=resolve_line_batch(item, payload),
                remarks=payload.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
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
    def update_line_item(self, transfer, line, payload):
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be updated on DRAFT stock transfers.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        old_data = StockTransferLineSerializer(line).data
        employee = self._get_employee()
        try:
            if any(k in payload for k in ('quantity', 'entered_quantity', 'entered_uom_id', 'entered_uom')):
                base_qty, entered_qty, entered_uom = resolve_line_quantity(line.item, payload)
                self._assert_source_availability(transfer, line.item, base_qty, exclude_line=line)
                line.quantity = base_qty
                line.entered_quantity = entered_qty
                line.entered_uom = entered_uom
            if 'source_bin_id' in payload:
                line.source_bin = resolve_bin(transfer.source_warehouse, payload.get('source_bin_id'))
            if 'destination_bin_id' in payload:
                line.destination_bin = resolve_bin(transfer.destination_warehouse, payload.get('destination_bin_id'))
            if 'remarks' in payload:
                line.remarks = payload['remarks']
            line.last_updated_by = employee
            line.save()
            new_data = StockTransferLineSerializer(line).data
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
    def delete_line_item(self, transfer, line):
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be deleted from DRAFT stock transfers.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=line
        )
        line.delete()
        return Response({'message': 'Line item removed.'}, status=STATUS.HTTP_200_OK)

    # ── Lifecycle ─────────────────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, transfer):
        employee = self._get_employee()
        try:
            self._service.submit_for_approval(transfer, employee)
            return Response({'message': f'Stock Transfer {transfer.transfer_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, transfer, payload):
        rejectable = {StockTransferStatus.DRAFT, StockTransferStatus.PENDING_APPROVAL}
        if transfer.status not in rejectable:
            return Response({'error': f'Stock Transfer cannot be rejected from status: '
                                      f'{transfer.get_status_display()}.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        reason = (payload.get('rejection_reason') or '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        StockTransfer.objects.filter(pk=transfer.pk).update(
            status=StockTransferStatus.REJECTED,
            rejected_by=employee,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        return Response({'message': f'Stock Transfer {transfer.transfer_no} rejected.'})

    @transaction.atomic
    def reverse(self, transfer, payload):
        reason = (payload.get('reversal_reason') or '').strip()
        if not reason:
            return Response({'error': 'reversal_reason is required.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            old_data = StockTransferDetailSerializer(transfer,context={'request':self.request}).data
            self._service.reverse(transfer, reversed_by=employee, reason=reason)
            transfer.refresh_from_db()
            new_data = StockTransferDetailSerializer(transfer,context={'request':self.request}).data
            changes = self.audit_logger._get_changes(new_data=new_data,old_data=old_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=transfer,
                changes=changes
            )
            return Response({'message': f'Stock Transfer {transfer.transfer_no} reversed.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('reverse failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
