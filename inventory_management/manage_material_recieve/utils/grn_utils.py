"""
GRN Utils
=========
Main CRUD and lifecycle utility class for GoodsReceiptNote.
Follows the same pattern as PurchaseOrderUtils and RequisitionUtils.

Lifecycle actions delegate to GRNApprovalService.
"""

import logging
from decimal import Decimal
from datetime import datetime, date
from django.db import transaction
from django.core.exceptions import ValidationError
from django.utils import timezone

from rest_framework.response import Response
from rest_framework import status as STATUS

from authentication.user_handler import UserHandler
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot
from system_manager.error_flattener import flatten_error

from inventory_management.manage_material_recieve.models import (
    GoodsReceiptNote, GoodsReceiptNoteLineItem, GoodsReceiptNoteStatus,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import (
    GRNApprovalService,
)
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db.models import Q
from system_manager.utils.system_manager_utils import SystemManager
from snapshot.serializers import CompanyModelSnapshotListSerializer
from procurement.purchase_order.models import PurchaseOrder,PurchaseOrderStatusChoices,PurchaseOrderLineItems
from procurement.purchase_order.serializers.purchase_order_line_item_serializers import POLineItemSerializer
from inventory_management.warehouse_management.models import Warehouse
from ..serializers.grn_line_serializers import GRNLineDetailSerializer
from accounting.models import Currency
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

# PO statuses that allow GRN creation
_GRN_ALLOWED_PO_STATUSES = {'APPROVED', 'SENT_TO_VENDOR', 'PARTIALLY_RECEIVED'}

# GRN statuses that allow modification
_EDITABLE_STATUSES = {GoodsReceiptNoteStatus.DRAFT}

# GRN statuses that allow line item changes
_LINE_EDITABLE_STATUSES = {GoodsReceiptNoteStatus.DRAFT}


class GRNUtils:

    def __init__(self, request):
        self.request = request
        self._approval_service = GRNApprovalService()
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

    def _grn_company_id(self, grn):
        """
        Resolve the company snapshot id for the GRN's company-permission check.
        Prefers the requisition → project → company chain; falls back to the
        purchaser's company snapshot so a PO without a linked requisition does not 500.
        """
        po = grn.purchase_order
        req = getattr(po, 'requisition', None)
        req_no = getattr(req, 'requisition_no', None) if req else None
        if req_no is not None:
            try:
                return req_no.project.project_type.company.id
            except AttributeError:
                pass
        purchaser = getattr(po, 'purchaser', None)
        company_ref_id = getattr(purchaser, 'company_reference_id', None)
        if company_ref_id:
            from snapshot.models import CompanyModelSnapShot
            snap = CompanyModelSnapShot.objects.filter(reference_id=company_ref_id).first()
            if snap:
                return snap.id
        return None
    
    def _utility_information(self):
        try:
            information = {}
            company_id = self.request.query_params.get('company_id')
            po_id = self.request.query_params.get('po_id')
            information['goods_receipt_note_status'] = dict(GoodsReceiptNoteStatus.choices)
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['purchase_orders'] = list(PurchaseOrder.objects.filter(exchange_currency__company__id=company_id,status__in=[PurchaseOrderStatusChoices.APPROVED,PurchaseOrderStatusChoices.PARTIALLY_RECEIVED])
                                                      .values('id','po_no'))
                information['warehouse'] = list(Warehouse.objects.filter(project__project_type__company__id=company_id).values('id','code','name'))
                information['currency'] = list(Currency.objects.filter(company__id=company_id).values('id','code','name'))
                if po_id:
                    information['po_lines'] = POLineItemSerializer(PurchaseOrderLineItems.objects.filter(purchase_order__id=po_id),many=True).data
            return information
        except Exception:
            raise

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_grns(self, params):
        """
        Return filtered GRN queryset.
        Params: status, purchase_order, warehouse, date_from, date_to, is_reversed
        """
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        qs = GoodsReceiptNote.objects.select_related(
            'purchase_order__supplier', 'warehouse', 'received_by',
            'purchase_order__purchaser',
        ).filter(purchase_order__requisition__requisition_no__project__project_type__company__id=company_id).order_by('-created_at')

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('purchase_order'):
            qs = qs.filter(purchase_order_id=params['purchase_order'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('date_from'):
            qs = qs.filter(receive_date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(receive_date__lte=params['date_to'])
        if params.get('is_reversed') is not None:
            qs = qs.filter(is_reversed=params['is_reversed'])
        if params.get('search'):
            search = params.get('search')
            qs = qs.filter(Q(grn_no__icontains=search)|
                           Q(challan_no__icontains=search)|
                           Q(purchase_order__po_no__icontains=search)| 
                           Q(status__icontains=search))

        return qs

    def get_grn_detail(self, pk):
        try:
            return GoodsReceiptNote.objects.select_related(
                'purchase_order__supplier',
                'purchase_order__purchaser',
                'purchase_order__purchase_currency',
                'warehouse',
                'received_by', 'inspected_by', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by',
                'journal_entry',
                'purchase_payable',
                'reversal_of',
            ).prefetch_related(
                'line_items__po_line_item__item',
                'line_items__po_line_item__order_unit',
            ).get(pk=pk), None
        except GoodsReceiptNote.DoesNotExist:
            return None, f'Goods Receipt Note not found.'

    # ── Create ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_grn(self, payload):
        """
        Create a new DRAFT GRN.

        Expected payload:
            purchase_order_id   (uuid, required)
            warehouse_id        (uuid, required)
            challan_no          (str, required)
            receive_date        (YYYY-MM-DD, required)
            transport_cost_currency_id  (uuid, optional)
            transport_cost_exchange_rate (decimal, default 1)
            remarks             (str, optional)
        """
        from procurement.purchase_order.models import PurchaseOrder

        employee = self._get_employee()
        SystemManager._check_user_company_permission(self.user_companies,self.user_company.id)
        po_id = payload.get('purchase_order_id')
        if not po_id:
            return Response({'error': 'purchase_order_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        warehouse_id = payload.get('warehouse_id')
        if not warehouse_id:
            return Response({'error': 'warehouse_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        challan_no = payload.get('challan_no', '').strip()
        if not challan_no:
            return Response({'error': 'challan_no is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        receive_date = payload.get('receive_date')
        if not receive_date:
            return Response({'error': 'receive_date is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        
        try:
            receive_date = datetime.strptime(receive_date, '%Y-%m-%d').date()
        except ValueError:
            return Response(
                {'error': 'Invalid receive_date format. Use YYYY-MM-DD.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        if receive_date > date.today():
            return Response(
                {'error': 'Receive Date cannot be a future date.'},
                status=STATUS.HTTP_400_BAD_REQUEST
            )

        try:
            po = PurchaseOrder.objects.select_related('supplier', 'purchaser').get(pk=po_id)
        except PurchaseOrder.DoesNotExist:
            return Response({'error': 'Purchase Order not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        if po.status not in _GRN_ALLOWED_PO_STATUSES:
            return Response({
                'error': (
                    f'GRN can only be created for APPROVED, SENT_TO_VENDOR, or PARTIALLY_RECEIVED '
                    f'purchase orders. Current PO status: {po.get_status_display()}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            grn = GoodsReceiptNote(
                purchase_order=po,
                warehouse_id=warehouse_id,
                challan_no=challan_no,
                receive_date=receive_date,
                received_by=employee,
                transport_cost_currency_id=payload.get('transport_cost_currency_id'),
                transport_cost_exchange_rate=Decimal(
                    str(payload.get('transport_cost_exchange_rate', '1'))
                ),
                remarks=payload.get('remarks', ''),
                created_by=employee,
                last_updated_by=employee,
                status=GoodsReceiptNoteStatus.DRAFT,
            )
            grn.save()

            AuditLogMixin().log_action(
                request=self.request,
                action='CREATE',
                instance=grn,
                changes={'grn_no': grn.grn_no, 'po_no': po.po_no},
            )

            self.bulk_add_line_items(grn,payload)

            from inventory_management.manage_material_recieve.serializers.grn_serializers import GRNDetailSerializer
            return Response({
                'message': f'Goods Receipt Note {grn.grn_no} created.',
                'data': GRNDetailSerializer(grn,context={'request':self.request}).data,
            }, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('create_grn failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Update ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def update_grn(self, grn, payload):
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        if grn.status not in _EDITABLE_STATUSES:
            return Response({
                'error': f'Only DRAFT GRNs can be updated. Current status: {grn.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee()
        updatable = [
            'challan_no', 'receive_date', 'warehouse_id',
            'transport_cost_currency_id', 'transport_cost_exchange_rate', 'remarks',
        ]

        # receive_date is optional on a partial update — only validate when supplied
        receive_date = payload.get('receive_date')
        if receive_date:
            try:
                receive_date = datetime.strptime(receive_date, '%Y-%m-%d').date()
            except (ValueError, TypeError):
                return Response(
                    {'error': 'Invalid receive_date format. Use YYYY-MM-DD.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )

            if receive_date > date.today():
                return Response(
                    {'error': 'Receive Date cannot be a future date.'},
                    status=STATUS.HTTP_400_BAD_REQUEST
                )
            payload['receive_date'] = receive_date

        try:
            for field in updatable:
                if field in payload:
                    setattr(grn, field, payload[field])
            grn.last_updated_by = employee
            grn.save()

            AuditLogMixin().log_action(request=self.request, action='UPDATE', instance=grn, changes=payload)

            from inventory_management.manage_material_recieve.serializers.grn_serializers import GRNDetailSerializer
            return Response({'message': f'GRN {grn.grn_no} updated.', 'data': GRNDetailSerializer(grn,context={'request':self.request}).data})

        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('update_grn failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    # ── Delete ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def delete_grn(self, grn):
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        if grn.status != GoodsReceiptNoteStatus.DRAFT:
            return Response({
                'error': f'Only DRAFT GRNs can be deleted. Current status: {grn.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        grn_no = grn.grn_no
        grn.delete()
        AuditLogMixin().log_action(request=self.request, action='DELETE', instance=grn, changes={})
        return Response({'message': f'GRN {grn_no} deleted.'}, status=STATUS.HTTP_200_OK)

    # ── Line Item CRUD ────────────────────────────────────────────────────────

    @transaction.atomic
    def fetch_line_item(self, grn_pk):
        try:
            grn = GoodsReceiptNote.objects.get(pk=grn_pk)
            search = self.request.query_params.get('search')
            queryset = GoodsReceiptNoteLineItem.objects.filter(grn=grn).order_by('-created_at')
            if search:
                queryset = queryset.filter(
                    Q(line_no__icontains=search)|
                    Q(po_line_item__item__sku__icontains=search)|
                    Q(po_line_item__item__name__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = GRNLineDetailSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        except Exception:
            raise

    @transaction.atomic
    def add_line_item(self, grn, payload):
        """
        Add a line item to a DRAFT GRN.

        Payload:
            po_line_item_id  (uuid, required)
            received_quantity (decimal, required > 0)
            transport_cost   (decimal, optional)
            load_unload_cost (decimal, optional)
            remarks          (str, optional)
        """
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        if grn.status not in _LINE_EDITABLE_STATUSES:
            return Response({
                'error': f'Line items can only be added to DRAFT GRNs.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        from procurement.purchase_order.models import PurchaseOrderLineItems

        employee = self._get_employee()
        po_line_id = payload.get('po_line_item_id')
        if not po_line_id:
            return Response({'error': 'po_line_item_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        received_qty = Decimal(str(payload.get('received_quantity', 0)))
        if received_qty <= _ZERO:
            return Response({'error': 'received_quantity must be greater than 0.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            po_line = PurchaseOrderLineItems.objects.select_related('item', 'purchase_order').get(
                pk=po_line_id
            )
        except PurchaseOrderLineItems.DoesNotExist:
            return Response({'error': 'PO line item not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        if po_line.purchase_order_id != grn.purchase_order_id:
            return Response({
                'error': 'PO line item does not belong to this GRN\'s purchase order.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Prevent duplicate GRN line for same PO line within this GRN
        if grn.line_items.filter(po_line_item=po_line).exists():
            return Response({
                'error': f'A line item for PO line {po_line.line_no} ({po_line.item.name}) already exists in this GRN.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        # Validate partial receipt ceiling against all existing approved GRNs
        already_received = po_line.received_quantity or _ZERO
        remaining = po_line.ordered_quantity - already_received
        if received_qty > remaining:
            return Response({
                'error': (
                    f'Received quantity ({received_qty}) exceeds remaining quantity '
                    f'({remaining}) for item "{po_line.item.name}". '
                    f'Ordered: {po_line.ordered_quantity}, Already received: {already_received}.'
                )
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            next_line_no = (grn.line_items.count() or 0) + 1
            line = GoodsReceiptNoteLineItem(
                grn=grn,
                line_no=next_line_no,
                po_line_item=po_line,
                received_quantity=received_qty,
                transport_cost=Decimal(str(payload.get('transport_cost', 0))),
                load_unload_cost=Decimal(str(payload.get('load_unload_cost', 0))),
                remarks=payload.get('remarks', ''),
                created_by=employee,
                last_updated_by=employee,
            )
            line.save()
            AuditLogMixin().log_action(request=self.request, action='CREATE', instance=grn)

            from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer
            return Response({
                'message': 'Line item added.',
                'data': GRNLineDetailSerializer(line).data,
            }, status=STATUS.HTTP_201_CREATED)

        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def bulk_add_line_items(self, grn, payload):
        
        payload = payload.get('lines')
        if grn.status not in _LINE_EDITABLE_STATUSES:
            return Response({'error': 'Line items can only be added to DRAFT GRNs.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        if not isinstance(payload, list) or not payload:
            return Response({'error': 'Payload must be a non-empty array of line items.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        from procurement.purchase_order.models import PurchaseOrderLineItems
        from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer

        employee = self._get_employee()
        created_lines = []
        errors = []

        for index, item in enumerate(payload):
            po_line_id = item.get('po_line_item_id')
            if not po_line_id:
                errors.append({'index': index, 'error': 'po_line_item_id is required.'})
                continue

            try:
                received_qty = Decimal(str(item.get('received_quantity', 0)))
            except Exception:
                errors.append({'index': index, 'error': 'received_quantity must be a valid number.'})
                continue

            if received_qty <= _ZERO:
                errors.append({'index': index, 'error': 'received_quantity must be greater than 0.'})
                continue

            try:
                po_line = PurchaseOrderLineItems.objects.select_related('item', 'purchase_order').get(pk=po_line_id)
            except PurchaseOrderLineItems.DoesNotExist:
                errors.append({'index': index, 'error': f'PO line item {po_line_id} not found.'})
                continue

            if po_line.purchase_order_id != grn.purchase_order_id:
                errors.append({'index': index, 'error': f'PO line item {po_line_id} does not belong to this GRN\'s purchase order.'})
                continue

            if grn.line_items.filter(po_line_item=po_line).exists():
                errors.append({'index': index, 'error': f'A line item for PO line {po_line.line_no} ({po_line.item.name}) already exists in this GRN.'})
                continue

            already_received = po_line.received_quantity or _ZERO
            remaining = po_line.ordered_quantity - already_received
            if received_qty > remaining:
                errors.append({'index': index, 'error': (
                    f'Received quantity ({received_qty}) exceeds remaining quantity '
                    f'({remaining}) for item "{po_line.item.name}". '
                    f'Ordered: {po_line.ordered_quantity}, Already received: {already_received}.'
                )})
                continue

            try:
                next_line_no = (grn.line_items.count() or 0) + len(created_lines) + 1
                line = GoodsReceiptNoteLineItem(
                    grn=grn,
                    line_no=next_line_no,
                    po_line_item=po_line,
                    received_quantity=received_qty,
                    transport_cost=Decimal(str(item.get('transport_cost', 0))),
                    load_unload_cost=Decimal(str(item.get('load_unload_cost', 0))),
                    remarks=item.get('remarks', ''),
                    created_by=employee,
                    last_updated_by=employee,
                )
                line.full_clean()
                line.save()
                AuditLogMixin().log_action(request=self.request, action='CREATE', instance=line)
                created_lines.append(line)
            except ValidationError as e:
                errors.append({'index': index, 'error': flatten_error(e)})

        if errors and not created_lines:
            return Response({'errors': errors}, status=STATUS.HTTP_400_BAD_REQUEST)

        response = {'message': f'{len(created_lines)} line item(s) added.', 'data': GRNLineDetailSerializer(created_lines, many=True).data}
        if errors:
            response['errors'] = errors
        return Response(response, status=STATUS.HTTP_201_CREATED)

    @transaction.atomic
    def update_line_item(self, grn, line, payload):
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        if grn.status not in _LINE_EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be modified on DRAFT GRNs.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer
        employee = self._get_employee()
        updatable = ['received_quantity', 'transport_cost', 'load_unload_cost', 'remarks']
        try:
            previous_data = GRNLineDetailSerializer(line).data
            for field in updatable:
                if field in payload:
                    setattr(line, field, Decimal(str(payload[field])) if field != 'remarks' else payload[field])
            line.last_updated_by = employee
            line.save()
            new_data = GRNLineDetailSerializer(line).data
            audit = AuditLogMixin()
            changes = audit._get_changes(new_data=new_data, old_data=previous_data)
            AuditLogMixin().log_action(request=self.request, action='UPDATE', instance=line,changes=changes)
            
            return Response({'message': 'Line item updated.', 'data': GRNLineDetailSerializer(line).data})

        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def delete_line_item(self, grn, line):
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        if grn.status not in _LINE_EDITABLE_STATUSES:
            return Response({'error': 'Lines can only be deleted from DRAFT GRNs.'}, status=STATUS.HTTP_400_BAD_REQUEST)
        line.delete()
        return Response({'message': 'Line item removed.'}, status=STATUS.HTTP_200_OK)

    # ── Lifecycle actions ─────────────────────────────────────────────────────

    @transaction.atomic
    def submit_for_approval(self, grn):
        """DRAFT → PENDING_APPROVAL (triggers signatory workflow)"""
        employee = self._get_employee()
        try:
            self._approval_service.submit_for_approval(grn, employee)
            return Response({'message': f'GRN {grn.grn_no} submitted for approval.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('submit_for_approval failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @transaction.atomic
    def reject(self, grn, payload):
        """Reject from DRAFT or PENDING_APPROVAL."""
        rejectable = {
            GoodsReceiptNoteStatus.DRAFT,
            GoodsReceiptNoteStatus.PENDING_APPROVAL,
        }
        if grn.status not in rejectable:
            return Response({
                'error': f'GRN cannot be rejected from status: {grn.get_status_display()}.'
            }, status=STATUS.HTTP_400_BAD_REQUEST)

        reason = payload.get('rejection_reason', '').strip()
        if not reason:
            return Response({'error': 'rejection_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee()
        GoodsReceiptNote.objects.filter(pk=grn.pk).update(
            status=GoodsReceiptNoteStatus.REJECTED,
            rejected_by=employee,
            rejected_at=timezone.now(),
            rejection_reason=reason,
            last_updated_by=employee,
        )
        AuditLogMixin().log_action(request=self.request, action='UPDATE', instance=grn,
                                   changes={'status': 'REJECTED', 'reason': reason})
        return Response({'message': f'GRN {grn.grn_no} rejected.'})

    @transaction.atomic
    def reverse(self, grn, payload):
        """Reverse an APPROVED GRN. All downstream effects are undone atomically."""
        SystemManager._check_user_company_permission(self.user_companies,self._grn_company_id(grn))
        reason = payload.get('reversal_reason', '').strip()
        if not reason:
            return Response({'error': 'reversal_reason is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        employee = self._get_employee()
        try:
            self._approval_service.reverse(grn, reversed_by=employee, reason=reason)
            return Response({'message': f'GRN {grn.grn_no} reversed successfully. All stock and accounting effects have been undone.'})
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('reverse_grn failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
