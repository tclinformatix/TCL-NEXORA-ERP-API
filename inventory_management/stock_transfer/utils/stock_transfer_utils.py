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
from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.company_scope import company_of_project, company_of_warehouse, document_company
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
                    employee_id=employee_id
                ).order_by('-created_at').first()
        except Exception:
            pass
        return None

    def _utility_information(self):
        from inventory_management.warehouse_management.models import Warehouse
        information = {'stock_transfer_status': dict(StockTransferStatus.choices)}
        information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data

        company_id = self.request.query_params.get('company_id')
        warehouse_id = self.request.query_params.get('warehouse_id')
        item_id = self.request.query_params.get('item_id')
        destination_warehouse_id = self.request.query_params.get('destination_warehouse_id')
        requisition_id = self.request.query_params.get('requisition_id')
        if company_id:
            # Warehouses now carry project_id/project_code so the UI can tell a project store
            # (needs a requisition) from a central/yard store (doesn't) and scope the
            # requisition picker to the destination's project.
            information['warehouses'] = list(
                Warehouse.objects.filter(
                    project__project_type__company__id=company_id,
                    project__project_location__in=self.user_locations,
                ).values('id', 'code', 'name', 'project_id', 'project__project_code')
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
                                                                              warehouse__project__project_location__in=self.user_locations,
                                                                              warehouse__id=warehouse_id).values('id','code','name'))
            if item_id:
                information['batch'] = list(Batch.objects.filter(company__id=company_id,item__id=item_id).values('id','batch_number'))

            # Approved requisitions that a transfer INTO the chosen destination warehouse can
            # fulfil: same receiving store (to_store) and still with pending transfer qty.
            if destination_warehouse_id:
                information['requisitions'] = self._fulfillable_requisitions(destination_warehouse_id)
            # Lines (with remaining transfer qty) of a chosen requisition, for the item picker.
            if requisition_id:
                information['requisition_lines'] = self._requisition_transfer_lines(requisition_id)

        return information

    def _fulfillable_requisitions(self, destination_warehouse_id):
        """
        APPROVED/RECIEVED requisitions whose to_store == the destination warehouse.
        A requisition with no From store is bought from a vendor, not transferred.
        """
        from requisition_management.models import Requisition
        rows = (
            Requisition.objects
            .filter(
                project__project_location__in=self.user_locations,
                to_store_id=destination_warehouse_id,
                from_store__isnull=False,
                requisition_status__in=['APPROVED', 'RECIEVED'],
            )
            .values('id', 'requisition_no', 'from_store_id', 'to_store_id',
                    'project_id', 'project__project_code')
            .order_by('-requisition_no')
        )
        return list(rows)

    def _requisition_transfer_lines(self, requisition_id):
        """Requisition lines with remaining transfer quantity, shaped for the item picker."""
        from requisition_management.models import RequisitionLineItem
        out = []
        lines = (
            RequisitionLineItem.objects
            .filter(requisition_id=requisition_id,
                    requisition__project__project_location__in=self.user_locations)
            .select_related('requisition_item__base_uom', 'unit')
            .order_by('line_no')
        )
        for l in lines:
            pending = l.get_pending_transfer_quantity()
            if pending <= _ZERO:
                continue
            item = l.requisition_item
            out.append({
                'requisition_line_id': str(l.pk),
                'line_no': l.line_no,
                'item_id': str(item.pk) if item else None,
                'item_name': getattr(item, 'name', None),
                'item_sku': getattr(item, 'sku', None),
                'requisition_quantity': l.requisition_quantity,
                'transferred_quantity': l.transferred_quantity,
                'pending_transfer': pending,
                'base_uom_symbol': getattr(getattr(item, 'base_uom', None), 'symbol', None),
                'base_uom_id': getattr(item, 'base_uom_id', None) if item else None,
            })
        return out

    def transfers_for_requisition(self, requisition_id):
        """
        Fulfilment view for a requisition detail page: the stock transfers delivering
        against it, plus the per-line transfer fulfilment (requisitioned / transferred /
        status). Mirrors the shape the material-issue consumption panel consumes.

        Sourced from the LINE-level link (`StockTransferLineItem.requisition_line`, or the PO
        provenance behind it) rather than the `StockTransfer.requisition` header FK alone, so a
        transfer whose lines serve the requisition is listed even when the header link is
        absent. The header FK is unioned in for transfers created straight from a requisition.

        DRAFT / PENDING_APPROVAL transfers are included so in-flight work is visible, flagged
        `counts_towards_fulfilment=False` — only APPROVED, non-reversed transfers move
        `RequisitionLineItem.transferred_quantity`.
        """
        from requisition_management.models import RequisitionLineItem
        from requisition_management.utils.fulfilment_sync import (
            _fulfils_requisition_line, resolve_requisition_line_for,
        )

        req_lines = list(
            RequisitionLineItem.objects
            .filter(requisition_id=requisition_id)
            .select_related('requisition_item').order_by('line_no')
        )

        # Which requisition line each transfer line delivers, and how much it moved.
        served = {}
        if req_lines:
            line_filter = Q()
            for l in req_lines:
                line_filter |= _fulfils_requisition_line(l.pk)
            for tl in (
                StockTransferLineItem.objects
                .filter(line_filter)
                .select_related('requisition_line', 'purchase_order_line__tagged_requisition_line')
            ):
                req_line = resolve_requisition_line_for(tl)
                if req_line is None:
                    continue
                served.setdefault(tl.stock_transfer_id, []).append({
                    'requisition_line_no': req_line.line_no,
                    'quantity': tl.quantity,
                })

        transfers = (
            StockTransfer.objects
            .filter(Q(pk__in=served.keys()) | Q(requisition_id=requisition_id))
            .select_related('destination_warehouse', 'source_warehouse')
            .order_by('-created_at')
            .distinct()
        )
        transfer_rows = [{
            'id': str(t.id),
            'transfer_no': t.transfer_no,
            'status': t.status,
            'status_display': t.get_status_display(),
            'transfer_date': t.transfer_date,
            'is_reversed': t.is_reversed,
            'source_warehouse_name': getattr(t.source_warehouse, 'name', None),
            'destination_warehouse_name': getattr(t.destination_warehouse, 'name', None),
            'counts_towards_fulfilment': (
                t.status == StockTransferStatus.APPROVED and not t.is_reversed
            ),
            'served_lines': served.get(t.id, []),
        } for t in transfers]

        line_fulfilment = [{
            'line_no': l.line_no,
            'item_name': getattr(l.requisition_item, 'name', None),
            'item_sku': getattr(l.requisition_item, 'sku', None),
            'requisition_quantity': l.requisition_quantity,
            'transferred_quantity': l.transferred_quantity,
            'pending_quantity': l.get_pending_transfer_quantity(),
            'transfer_status': l.transfer_status,
            'transfer_status_display': l.get_transfer_status_display(),
        } for l in req_lines]

        counted = [r for r in transfer_rows if r['counts_towards_fulfilment']]
        return {
            'transfers': transfer_rows,
            'line_fulfilment': line_fulfilment,
            'totals': {
                'transfer_count': len(transfer_rows),
                'counted_transfer_count': len(counted),
            },
        }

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
            .filter(warehouse_id=warehouse_id, 
                    warehouse__project__project_location__in=self.user_locations,
                    stock_status='AVAILABLE', quantity__gt=0)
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
        ).filter(company__id=company_id,
                 source_warehouse__project__project_location__in=self.user_locations).order_by('-created_at')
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
        try:
            source = Warehouse.objects.get(pk=payload['source_warehouse_id'])
            destination = Warehouse.objects.get(pk=payload['destination_warehouse_id'])
            company = document_company(
                self.request, company_of_warehouse(source), company_of_warehouse(destination))
            transfer = StockTransfer(
                company=company,
                source_warehouse=source,
                destination_warehouse=destination,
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
                # Only items on hand in the source store can be transferred.
                self._assert_source_availability(transfer, item, base_qty)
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
    def create_from_requisition(self, payload):
        """
        Seed a DRAFT transfer that fulfils an approved requisition: source = from_store,
        destination = to_store, and one line per requisition line with remaining transfer
        quantity. Mirrors MaterialIssueService.create_from_requisition on the delivery axis.
        """
        from requisition_management.models import Requisition

        employee = self._get_employee()
        try:
            requisition = Requisition.objects.select_related(
                'from_store', 'to_store',
            ).get(pk=payload['requisition_id'])
            if requisition.requisition_status not in ('APPROVED', 'RECIEVED'):
                raise ValidationError(
                    f'Requisition {requisition.requisition_no} must be APPROVED to raise a '
                    f'fulfilling transfer.'
                )
            if not requisition.to_store_id:
                raise ValidationError('Requisition has no receiving store (to_store).')
            if not requisition.from_store_id:
                raise ValidationError(
                    f"Requisition {requisition.requisition_no} has no From store — its items are "
                    f"purchased from a vendor, so it can't be fulfilled by a stock transfer."
                )
            if requisition.from_store_id == requisition.to_store_id:
                raise ValidationError(
                    'Requisition source and destination stores are the same; a transfer '
                    'is not applicable.'
                )

            company = document_company(self.request, company_of_project(requisition.project))
            transfer = StockTransfer(
                company=company,
                source_warehouse=requisition.from_store,
                destination_warehouse=requisition.to_store,
                requisition=requisition,
                status=StockTransferStatus.DRAFT,
                transfer_date=payload.get('transfer_date') or timezone.now().date(),
                transferred_by=employee,
                reason=payload.get('reason') or f'Fulfilment of requisition {requisition.requisition_no}',
                remarks=payload.get('remarks'),
                created_by=employee,
                last_updated_by=employee,
            )
            transfer.save()

            # Only items actually in the SOURCE store go through. Resolve available stock
            # up front (one query) so a line is staged only when its item is on hand, capped
            # to what's available — instead of seeding every requisition line and failing
            # later at approval.
            req_lines = list(
                requisition.line_items.select_related('requisition_item').order_by('line_no')
            )
            atp_map = self._source_atp_map(
                requisition.from_store_id, [l.requisition_item_id for l in req_lines if l.requisition_item_id]
            )
            src = getattr(requisition.from_store, 'code', None) or \
                getattr(requisition.from_store, 'name', None) or 'the source store'

            idx = 0
            not_in_store, capped = [], []
            for req_line in req_lines:
                pending = req_line.get_pending_transfer_quantity()
                if pending <= _ZERO:
                    continue  # already fully delivered by an earlier transfer
                item = req_line.requisition_item
                avail = atp_map.get(item.pk, _ZERO)
                if avail <= _ZERO:
                    not_in_store.append(getattr(item, 'name', str(item.pk)))
                    continue
                stage_qty = pending if pending <= avail else avail
                atp_map[item.pk] = avail - stage_qty  # consume, in case another line shares the item
                if stage_qty < pending:
                    capped.append(f'{getattr(item, "name", "item")} ({stage_qty} of {pending})')
                idx += 1
                StockTransferLineItem(
                    stock_transfer=transfer,
                    line_no=idx,
                    item=item,
                    quantity=stage_qty,
                    entered_quantity=stage_qty,
                    requisition_line=req_line,
                    created_by=employee,
                    last_updated_by=employee,
                ).save()

            if idx == 0:
                if not_in_store:
                    raise ValidationError(
                        f'None of the requisitioned items are in stock at {src}: '
                        f'{", ".join(not_in_store)}. Nothing to transfer.'
                    )
                raise ValidationError(
                    f'Requisition {requisition.requisition_no} has no quantity left to transfer.'
                )

            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=transfer,
                                       operation=f'Stock Transfer created from requisition {requisition.requisition_no}')
            message = f'Stock Transfer {transfer.transfer_no} created from requisition.'
            notes = []
            if not_in_store:
                notes.append(f'Not in stock at {src} (skipped): {", ".join(not_in_store)}')
            if capped:
                notes.append(f'Limited to available stock: {", ".join(capped)}')
            if notes:
                message = f'{message} {" | ".join(notes)}'
            return Response({'message': message,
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
            moved = any(str(old_data.get(f)) != str(getattr(transfer, f'{f}_id'))
                        for f in ('source_warehouse', 'destination_warehouse'))
            if moved:
                owners = [company_of_warehouse(w) for w in
                          (transfer.source_warehouse, transfer.destination_warehouse)]
                if any(owners):   # a store nobody owns leaves the company as it was
                    transfer.company = document_company(self.request, *owners)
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
        src = getattr(transfer.source_warehouse, 'code', None) or \
            getattr(transfer.source_warehouse, 'name', None) or 'the source warehouse'
        # Item not stocked in the source store at all — a clearer message than "0 available".
        if atp <= _ZERO:
            raise ValidationError(
                f'"{getattr(item, "name", "Item")}" is not in stock at {src}. '
                f'Only items available in the source store can be transferred.'
            )
        sibling_qs = transfer.line_items.filter(item=item)
        if exclude_line is not None:
            sibling_qs = sibling_qs.exclude(pk=exclude_line.pk)
        committed = sibling_qs.aggregate(total=Sum('quantity'))['total'] or _ZERO
        headroom = atp - committed
        if (base_qty or _ZERO) > headroom:
            capped = headroom if headroom > _ZERO else _ZERO
            raise ValidationError(
                f'"{getattr(item, "name", "Item")}": requested {base_qty} exceeds the '
                f'available quantity of {capped} at {src}.'
            )

    def _source_atp_map(self, warehouse_id, item_ids):
        """Available-to-promise (Σqty − Σreserved) per item in the source warehouse."""
        from inventory_management.stock_management.models import WarehouseStockBalance
        out = {}
        rows = (
            WarehouseStockBalance.objects
            .filter(warehouse_id=warehouse_id, item_id__in=list(item_ids), stock_status='AVAILABLE')
            .values('item_id')
            .annotate(qty=Sum('quantity'), reserved=Sum('reserved_quantity'))
        )
        for r in rows:
            out[r['item_id']] = (r['qty'] or _ZERO) - (r['reserved'] or _ZERO)
        return out

    def _resolve_requisition_line(self, transfer, *, item_id=None, requisition_line_id=None,
                                  qty=None, exclude_line=None):
        """
        For a requisition-linked transfer, resolve (and validate) the requisition line an
        added/updated line delivers against: the item must be on the requisition and the
        cumulative transfer per requisition line must stay within its remaining headroom.
        Returns the RequisitionLineItem, or None when the transfer has no requisition.
        """
        if not transfer.requisition_id:
            return None
        requisition = transfer.requisition
        lines = {str(l.pk): l for l in requisition.line_items.select_related('requisition_item').all()}

        req_line = None
        if requisition_line_id:
            req_line = lines.get(str(requisition_line_id))
            if req_line is None:
                raise ValidationError(
                    f'Requisition line does not belong to {requisition.requisition_no}.'
                )
            # The staged item must be the requisition line's own item — never allow a
            # different item to ride on a requisition line (submit re-checks this too).
            if item_id is not None and str(req_line.requisition_item_id) != str(item_id):
                raise ValidationError(
                    f'Selected item does not match requisition line {req_line.line_no} '
                    f'({getattr(req_line.requisition_item, "name", "item")}).'
                )
        else:
            matches = [l for l in lines.values() if str(l.requisition_item_id) == str(item_id)]
            if not matches:
                raise ValidationError(
                    f'Item is not on requisition {requisition.requisition_no}; only '
                    f'requisitioned items can be transferred to this project store.'
                )
            if len(matches) > 1:
                raise ValidationError(
                    'This item appears on multiple requisition lines; select a specific one.'
                )
            req_line = matches[0]

        if qty is not None:
            sibling_qs = transfer.line_items.filter(requisition_line_id=req_line.pk)
            if exclude_line is not None:
                sibling_qs = sibling_qs.exclude(pk=exclude_line.pk)
            committed = sibling_qs.aggregate(total=Sum('quantity'))['total'] or _ZERO
            headroom = req_line.get_pending_transfer_quantity() - committed
            if (qty or _ZERO) > headroom:
                capped = headroom if headroom > _ZERO else _ZERO
                raise ValidationError(
                    f'{getattr(req_line.requisition_item, "name", "Item")}: requested {qty} '
                    f'exceeds the remaining requisition quantity of {capped}.'
                )
        return req_line

    @transaction.atomic
    def add_line_item(self, transfer, payload):
        from inventory_management.models import Item
        if transfer.status not in _EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be added to DRAFT stock transfers.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        employee = self._get_employee()
        try:
            next_no = (transfer.line_items.count() or 0) + 1
            # Requisition-linked transfers may only deliver requisitioned items: resolve the
            # requisition line first (rejecting non-requisitioned or item-mismatched picks)
            # and take the item FROM it, so the stored item is always the requisition line's
            # own item rather than whatever item_id the payload carried.
            if transfer.requisition_id:
                req_line = self._resolve_requisition_line(
                    transfer, item_id=payload.get('item_id'),
                    requisition_line_id=payload.get('requisition_line_id'),
                )
                item = req_line.requisition_item
            else:
                req_line = None
                item = Item.objects.get(pk=payload['item_id'])
            base_qty, entered_qty, entered_uom = resolve_line_quantity(item, payload)
            self._assert_source_availability(transfer, item, base_qty)
            # Enforce the per-requisition-line remaining transfer headroom.
            if req_line is not None:
                self._resolve_requisition_line(
                    transfer, requisition_line_id=req_line.pk, qty=base_qty,
                )
            line_item = StockTransferLineItem(
                stock_transfer=transfer,
                line_no=next_no,
                item=item,
                quantity=base_qty,
                entered_quantity=entered_qty,
                entered_uom=entered_uom,
                requisition_line=req_line,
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
                # Requisition-linked: new qty must stay within the requisition line headroom.
                if transfer.requisition_id and line.requisition_line_id:
                    self._resolve_requisition_line(
                        transfer, requisition_line_id=line.requisition_line_id,
                        qty=base_qty, exclude_line=line,
                    )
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
