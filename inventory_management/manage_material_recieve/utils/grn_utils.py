"""
GRN Utils
=========
Main CRUD and lifecycle utility class for GoodsReceiptNote.
Follows the same pattern as PurchaseOrderUtils and RequisitionUtils.

Lifecycle actions delegate to GRNApprovalService.
"""

from system_manager.utils.metadata_builder import MetadataBuilder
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
    GoodsReceiptNoteSource,
)
from inventory_management.manage_material_recieve.utils.grn_approval_service import (
    GRNApprovalService,
)
from inventory_management.manage_material_recieve.utils.grn_creation_service import (
    GRN_ALLOWED_PO_STATUSES,
    LINE_EDITABLE_STATUSES,
    RECEIVABLE_REQUISITION_STATUSES,
    GRNCreationService,
)
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from django.db import models
from django.db.models import Q
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.utils.company_scope import require_project_access
from snapshot.serializers import CompanyModelSnapshotListSerializer
from procurement.purchase_order.models import PurchaseOrder,PurchaseOrderStatusChoices,PurchaseOrderLineItems
from procurement.purchase_order.serializers.purchase_order_line_item_serializers import POLineItemSerializer
from inventory_management.warehouse_management.models import Warehouse
from ..serializers.grn_line_serializers import GRNLineDetailSerializer
from accounting.models import Currency
logger = logging.getLogger(__name__)

_ZERO = Decimal('0')

# Receipt eligibility now lives with the creation rules, so the UI and bulk upload
# cannot drift apart on what may be received.
_GRN_ALLOWED_PO_STATUSES = GRN_ALLOWED_PO_STATUSES
_RECEIVABLE_REQUISITION_STATUSES = RECEIVABLE_REQUISITION_STATUSES

# GRN statuses that allow modification
_EDITABLE_STATUSES = {GoodsReceiptNoteStatus.DRAFT}

# GRN statuses that allow line item changes
_LINE_EDITABLE_STATUSES = LINE_EDITABLE_STATUSES


class GRNUtils:

    def __init__(self, request):
        self.request = request
        self._approval_service = GRNApprovalService()
        self.user_company,self.user_companies = self.user_access_service_utils.get_user_company()
        self.user_location,self.user_locations = self.user_access_service_utils.get_user_location()

    def _creation_service(self):
        """
        The request-free creation rules, shared with bulk upload.

        Everything about *how* a receipt is built lives in `GRNCreationService`;
        the methods below only add the HTTP shape (status codes, serialised
        payloads) and the company-permission check.
        """
        return GRNCreationService(
            employee=self._get_employee(), audit_request=self.request,
        )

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
        The company snapshot id for the GRN's company-permission check.

        Both source chains live in `GRNCreationService.resolve_grn_company` — QC
        needs the same answer, and two copies of this walk had already drifted.
        """
        company = GRNCreationService.resolve_grn_company(grn)
        return company.id if company else None

    def _utility_information(self):
        from requisition_management.models import Requisition, RequisitionLineItem
        from accounting.models import CompanyAccountingConfig

        builder = MetadataBuilder(self.request, user_locations=self.user_locations)
        po_id = builder.param('po_id')
        requisition_id = builder.param('requisition_id')
        warehouse_id = builder.param('warehouse_id')

        if builder.wants('static'):
            builder.add_choices('goods_receipt_note_status', GoodsReceiptNoteStatus.choices)
            builder.add_choices('source_types', GoodsReceiptNoteSource.choices)
            builder.add_companies(self.user_companies)
        if builder.wants('purchase_orders'):
            builder.add_list('purchase_orders', PurchaseOrder.objects.filter(
                company__id=builder.require_company(),
                status__in=[PurchaseOrderStatusChoices.APPROVED, PurchaseOrderStatusChoices.PARTIALLY_RECEIVED],
            ).order_by('-created_at'),
                ['id', 'po_no', 'settlement_mode', 'settlement_employee__employee_full_name'], ['po_no'])
        if builder.wants('warehouse'):
            builder.add_warehouse(key='warehouse')
        if builder.wants('currency'):
            builder.add_currency(key='currency')
        if builder.wants('base_currency_id'):
            # The form defaults the transport currency to the base one (rate 1).
            builder.add_value('base_currency_id', (
                CompanyAccountingConfig.objects.filter(company__id=builder.require_company())
                .values_list('currency_id', flat=True).first()
            ))
        if builder.wants('po_lines') and po_id:
            # select_related the shop bill: the GRN modal groups the lines
            # by shop and challan for an employee-settled purchase. Document lines: unpaginated.
            builder.add_value('po_lines', POLineItemSerializer(
                PurchaseOrderLineItems.objects
                .filter(purchase_order__id=po_id)
                .select_related('challan__supplier', 'item', 'order_unit'),
                many=True,
            ).data)
            # The chosen PO's settlement details, so the form needn't page through the PO list.
            builder.add_value('po_header', PurchaseOrder.objects.filter(pk=po_id).values(
                'id', 'po_no', 'settlement_mode', 'settlement_employee__employee_full_name').first())

        if builder.wants('requisitions_general') or (builder.wants('requisition_general_lines') and requisition_id):
            # Requisitions in this company that have GENERAL_ITEMS lines still open to
            # receive (requisition_quantity > received_quantity).
            open_general = RequisitionLineItem.objects.filter(
                requisition__project__project_type__company__id=builder.require_company(),
                requisition__project__project_location__in=self.user_locations,
                requisition__requisition_status__in=_RECEIVABLE_REQUISITION_STATUSES,
                requisition_item_type='GENERAL_ITEMS',
            ).filter(received_quantity__lt=models.F('requisition_quantity'))
            if builder.wants('requisitions_general'):
                builder.add_list('requisitions_general', Requisition.objects.filter(
                    id__in=open_general.values_list('requisition_id', flat=True)
                ).order_by('-requisition_no'), ['id', 'requisition_no'], ['requisition_no'])
            if builder.wants('requisition_general_lines') and requisition_id:
                lines = open_general.filter(
                    requisition_id=requisition_id
                ).select_related('requisition_item')
                builder.add_value('requisition_general_lines', [
                    {
                        'requisition_line_id': str(l.id),
                        'item_id': str(l.requisition_item_id),
                        'item_sku': getattr(l.requisition_item, 'sku', None),
                        'item_name': getattr(l.requisition_item, 'name', None),
                        'requisition_quantity': l.requisition_quantity,
                        'received_quantity': l.received_quantity,
                        'pending_receive': (l.requisition_quantity or _ZERO) - (l.received_quantity or _ZERO),
                        # Default the receipt unit cost from the requisition line's own price
                        # (the requisitioned rate); fall back to the live moving-average if the
                        # requisition carries no price. Stays editable in the form.
                        'default_unit_cost': (
                            l.unit_price if (l.unit_price or _ZERO) > _ZERO
                            else self._moving_avg_unit_cost(l.requisition_item_id, warehouse_id)
                        ),
                    }
                    for l in lines
                ])
        return builder.build()

    def _moving_avg_unit_cost(self, item_id, warehouse_id):
        """Live moving-average unit cost of AVAILABLE stock — see `GRNCreationService`."""
        return GRNCreationService.moving_avg_unit_cost(item_id, warehouse_id)

    # ── Fetch ─────────────────────────────────────────────────────────────────

    def fetch_grns(self, params):
        """
        Return filtered GRN queryset.
        Params: status, purchase_order, requisition, warehouse, date_from, date_to, is_reversed
        """
        company_id = params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        # Scope by the receiving warehouse's project: `warehouse` is mandatory on every
        # GRN regardless of source, so this covers PO receipts and requisition-general
        # receipts alike. Walking `purchase_order -> requisition -> project` instead
        # silently dropped direct/RFQ POs (no requisition) and every requisition-source
        # GRN (no purchase_order), because those are inner joins.
        qs = GoodsReceiptNote.objects.select_related(
            'purchase_order__supplier', 'warehouse', 'received_by',
            'purchase_order__purchaser', 'purchase_order__settlement_employee', 'requisition',
        ).prefetch_related(
            'line_items__po_line_item__challan__supplier',
        ).filter(
            warehouse__project__project_type__company__id=company_id,
            warehouse__project__project_location__in=self.user_locations,
        ).order_by('-created_at')

        if params.get('status'):
            qs = qs.filter(status=params['status'])
        if params.get('source_type'):
            qs = qs.filter(source_type=params['source_type'])
        if params.get('purchase_order'):
            qs = qs.filter(purchase_order_id=params['purchase_order'])
        if params.get('requisition'):
            qs = qs.filter(requisition_id=params['requisition'])
        if params.get('warehouse'):
            qs = qs.filter(warehouse_id=params['warehouse'])
        if params.get('supplier'):
            # Either the PO's supplier, or the shop on one of this receipt's lines
            # (an employee purchase has no PO-level supplier at all).
            qs = qs.filter(
                Q(purchase_order__supplier_id=params['supplier'])
                | Q(line_items__po_line_item__challan__supplier_id=params['supplier'])
            ).distinct()
        if params.get('challan'):
            token = str(params['challan']).strip()
            qs = qs.filter(
                Q(challan_no__iexact=token)
                | Q(line_items__po_line_item__challan__challan_no__iexact=token)
                | Q(line_items__po_line_item__challan__invoice_no__iexact=token)
            ).distinct()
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
                           # An employee purchase has no header challan — its numbers
                           # sit on the shop bills its lines belong to.
                           Q(line_items__po_line_item__challan__challan_no__icontains=search)|
                           Q(line_items__po_line_item__challan__invoice_no__icontains=search)|
                           Q(line_items__po_line_item__challan__supplier__supplier_name__icontains=search)|
                           Q(purchase_order__po_no__icontains=search)| 
                           Q(status__icontains=search)).distinct()

        return qs

    def get_grn_detail(self, pk):
        try:
            return GoodsReceiptNote.objects.select_related(
                'purchase_order__supplier',
                'purchase_order__purchaser',
                'purchase_order__settlement_employee',
                'purchase_order__purchase_currency',
                'requisition',
                'warehouse',
                'received_by', 'inspected_by', 'approved_by', 'rejected_by',
                'created_by', 'last_updated_by',
                'journal_entry',
                'purchase_payable',
                'reversal_of',
            ).prefetch_related(
                'line_items__po_line_item__item',
                'line_items__po_line_item__order_unit',
                'line_items__po_line_item__challan__supplier',
                'line_items__item',
                'line_items__requisition_line__requisition_item',
            ).get(pk=pk), None
        except GoodsReceiptNote.DoesNotExist:
            return None, f'Goods Receipt Note not found.'

    # ── Create ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def create_grn(self, payload):
        """
        Create a new DRAFT GRN against a purchase order.

        Expected payload:
            purchase_order_id   (uuid, required)
            warehouse_id        (uuid, required)
            challan_no          (str, required)
            receive_date        (YYYY-MM-DD, required)
            transport_cost_currency_id  (uuid, optional; the exchange rate is
                                         derived from FX Rates, never sent)
            landed_cost_allocation_method (str, optional)
            remarks             (str, optional)
            lines               (array, required)

        The rules live in `GRNCreationService` so bulk upload runs exactly the
        same code; this only adds the HTTP shape.
        """
        from procurement.purchase_order.models import PurchaseOrder

        po_id = payload.get('purchase_order_id')
        if not po_id:
            return Response({'error': 'purchase_order_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        # Kept as a 404 rather than folded into the service's ValidationError,
        # because that is the status this endpoint has always returned.
        try:
            po = PurchaseOrder.objects.select_related('supplier', 'purchaser').get(pk=po_id)
        except (PurchaseOrder.DoesNotExist, ValueError, TypeError):
            return Response({'error': 'Purchase Order not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        owner = GRNCreationService.resolve_po_company(po)
        if owner is not None:
            SystemManager._check_user_company_permission(self.user_companies, owner.pk)

        try:
            grn, line_errors = self._creation_service().create_po_grn(
                po=po,
                warehouse_id=payload.get('warehouse_id'),
                challan_no=payload.get('challan_no'),
                receive_date=payload.get('receive_date'),
                lines=payload.get('lines'),
                transport_cost_currency_id=payload.get('transport_cost_currency_id'),
                landed_cost_allocation_method=payload.get(
                    'landed_cost_allocation_method',
                ),
                remarks=payload.get('remarks', ''),
            )
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('create_grn failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        from inventory_management.manage_material_recieve.serializers.grn_serializers import GRNDetailSerializer
        response = {
            'message': f'Goods Receipt Note {grn.grn_no} created.',
            'data': GRNDetailSerializer(grn,context={'request':self.request}).data,
        }
        # Previously these were discarded, so a receipt could come back 201 with
        # lines silently missing. Reported now, the same way the requisition
        # receipt has always reported them.
        if line_errors:
            response['errors'] = line_errors
        return Response(response, status=STATUS.HTTP_201_CREATED)

    # ── Create from requisition (general items) ─────────────────────────────────

    @transaction.atomic
    def create_from_requisition(self, payload):
        """
        Create a DRAFT GRN that receives a requisition's GENERAL (non-budget) items
        straight into stock — no PO, no supplier, no payable.

        Expected payload:
            requisition_id  (uuid, required)
            warehouse_id    (uuid, required)
            receive_date    (YYYY-MM-DD, required)
            remarks         (str, optional)
            lines: [ {requisition_line_id, received_quantity, received_unit_cost,
                      bin_id?, remarks?}, ... ]  (required, non-empty)
        """
        from requisition_management.models import Requisition

        requisition_id = payload.get('requisition_id')
        if not requisition_id:
            return Response({'error': 'requisition_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            requisition = Requisition.objects.get(pk=requisition_id)
        except (Requisition.DoesNotExist, ValueError, TypeError):
            return Response({'error': 'Requisition not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        require_project_access(self.user_companies, requisition.project)

        try:
            grn, line_errors = self._creation_service().create_requisition_grn(
                requisition=requisition,
                warehouse_id=payload.get('warehouse_id'),
                receive_date=payload.get('receive_date'),
                lines=payload.get('lines'),
                remarks=payload.get('remarks', ''),
            )
        except ValidationError as e:
            # The service raises when nothing landed, which also rolls the header
            # back — so a receipt with no lines is never persisted.
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.error('create_from_requisition failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        from inventory_management.manage_material_recieve.serializers.grn_serializers import GRNDetailSerializer
        response = {
            'message': f'Goods Receipt Note {grn.grn_no} created from requisition '
                       f'{requisition.requisition_no}.',
            'data': GRNDetailSerializer(grn, context={'request': self.request}).data,
        }
        if line_errors:
            response['errors'] = line_errors
        return Response(response, status=STATUS.HTTP_201_CREATED)

    @transaction.atomic
    def bulk_add_requisition_lines(self, grn, payload):
        """Seed the general-items receipt lines. Rules live in `GRNCreationService`."""
        lines = payload.get('lines')
        if not isinstance(lines, list) or not lines:
            return Response({'error': 'Payload must have a non-empty "lines" array.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

        from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer

        try:
            created_lines, errors = self._creation_service().add_requisition_lines(
                grn, lines,
            )
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        if errors and not created_lines:
            return Response({'errors': errors}, status=STATUS.HTTP_400_BAD_REQUEST)
        response = {'message': f'{len(created_lines)} line item(s) added.',
                    'data': GRNLineDetailSerializer(created_lines, many=True).data}
        if errors:
            response['errors'] = errors
        return Response(response, status=STATUS.HTTP_201_CREATED)

    def _resolve_requisition_receipt_line(self, grn, *, requisition_line_id, received_qty,
                                          exclude_line=None):
        """
        Validate a general-items receipt line against its requisition line.

        Thin wrapper over `GRNCreationService.resolve_requisition_receipt_line`: the
        only request-side concern is working out how much this GRN's *own* draft
        lines have already claimed, which the service takes as a number.
        """
        sibling_qs = grn.line_items.filter(requisition_line_id=requisition_line_id)
        if exclude_line is not None:
            sibling_qs = sibling_qs.exclude(pk=exclude_line.pk)
        drafted = sum((l.received_quantity or _ZERO) for l in sibling_qs)

        return GRNCreationService.resolve_requisition_receipt_line(
            grn.requisition, requisition_line_id, received_qty, drafted=drafted,
        )

    # ── Transport exchange rate preview ───────────────────────────────────────

    def transport_rate_preview(self, params):
        """
        The rate a GRN would get for ``currency_id`` on ``receive_date`` — read-only
        display for the form. Saving derives it again; this never sets it.
        """
        from snapshot.models import CompanyModelSnapShot

        company_id = params.get('company_id')
        try:
            SystemManager._check_user_company_permission(self.user_companies, company_id)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_403_FORBIDDEN)
        company = CompanyModelSnapShot.objects.filter(pk=company_id).first()
        try:
            as_of = (
                datetime.strptime(params['receive_date'], '%Y-%m-%d').date()
                if params.get('receive_date') else date.today()
            )
            rate = GRNCreationService.resolve_transport_rate(
                company, params.get('currency_id'), as_of,
            )
        except (ValueError, TypeError):
            return Response({'error': 'Invalid receive_date format. Use YYYY-MM-DD.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        return Response({'rate': str(rate), 'as_of': as_of.isoformat()})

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
            'transport_cost_currency_id', 'remarks',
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

        # The database no longer makes challan numbers unique (two suppliers
        # legitimately both use "001"), so an edited number is checked here the
        # same way creation checks it.
        if 'challan_no' in payload and grn.purchase_order_id:
            new_challan = str(payload.get('challan_no') or '').strip()
            if grn.purchase_order.is_employee_settled:
                payload['challan_no'] = None
            elif new_challan and new_challan.lower() != str(grn.challan_no or '').lower():
                try:
                    GRNCreationService.ensure_challan_unused(grn.purchase_order, new_challan)
                except ValidationError as e:
                    return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            for field in updatable:
                if field in payload:
                    setattr(grn, field, payload[field])
            # The exchange rate follows the currency and the receive date; it is
            # re-derived on every draft save, and the *_base totals with it.
            grn.transport_cost_exchange_rate = GRNCreationService.resolve_transport_rate(
                GRNCreationService.resolve_grn_company(grn),
                grn.transport_cost_currency_id, grn.receive_date,
            )
            grn._recalculate_totals()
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
                    Q(po_line_item__item__name__icontains=search)|
                    Q(item__sku__icontains=search)|
                    Q(item__name__icontains=search)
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

        # General-items requisition receipts take a different line shape.
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            return self.bulk_add_requisition_lines(grn, {'lines': [payload]})

        from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer

        try:
            created_lines, errors = self._creation_service().add_po_lines(grn, [payload])
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

        if not created_lines:
            message = errors[0]['error'] if errors else 'Line item could not be added.'
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        return Response({
            'message': 'Line item added.',
            'data': GRNLineDetailSerializer(created_lines[0]).data,
        }, status=STATUS.HTTP_201_CREATED)

    @transaction.atomic
    def bulk_add_line_items(self, grn, payload):
        """Add PO receipt lines. Rules live in `GRNCreationService`."""
        lines = payload.get('lines')
        if not isinstance(lines, list) or not lines:
            return Response({'error': 'Payload must be a non-empty array of line items.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        from inventory_management.manage_material_recieve.serializers.grn_line_serializers import GRNLineDetailSerializer

        try:
            created_lines, errors = self._creation_service().add_po_lines(grn, lines)
        except ValidationError as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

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

        # General-items requisition receipt line: item is locked on edit; only quantity
        # (capped at pending-receive), unit cost and remarks change.
        if grn.source_type == GoodsReceiptNoteSource.REQUISITION_GENERAL:
            previous_data = GRNLineDetailSerializer(line).data
            if 'received_quantity' in payload:
                resolved, err = self._resolve_requisition_receipt_line(
                    grn, requisition_line_id=line.requisition_line_id,
                    received_qty=payload['received_quantity'], exclude_line=line,
                )
                if err:
                    return Response({'error': err}, status=STATUS.HTTP_400_BAD_REQUEST)
                line.received_quantity = resolved[1]
            if 'received_unit_cost' in payload:
                uc = Decimal(str(payload['received_unit_cost']))
                if uc <= _ZERO:
                    return Response({'error': 'received_unit_cost must be greater than 0.'},
                                    status=STATUS.HTTP_400_BAD_REQUEST)
                line.received_unit_cost = uc.quantize(Decimal('0.001'))
            if 'remarks' in payload:
                line.remarks = payload['remarks']
            if 'bin_id' in payload:
                line.bin_id = payload['bin_id']
            line.last_updated_by = employee
            try:
                line.save()
            except ValidationError as e:
                return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
            new_data = GRNLineDetailSerializer(line).data
            changes = AuditLogMixin()._get_changes(new_data=new_data, old_data=previous_data)
            AuditLogMixin().log_action(request=self.request, action='UPDATE', instance=line, changes=changes)
            return Response({'message': 'Line item updated.', 'data': GRNLineDetailSerializer(line).data})

        updatable = ['received_quantity', 'transport_cost', 'load_unload_cost', 'remarks']
        try:
            previous_data = GRNLineDetailSerializer(line).data
            for field in updatable:
                if field in payload:
                    setattr(line, field, Decimal(str(payload[field])) if field != 'remarks' else payload[field])
            if 'challan_quantity' in payload:
                # Optional: blank clears it. What the supplier's challan says, not what arrived.
                raw = payload['challan_quantity']
                line.challan_quantity = None if raw in (None, '') else Decimal(str(raw))
                if line.challan_quantity is not None and line.challan_quantity < _ZERO:
                    return Response({'error': 'challan_quantity cannot be negative.'},
                                    status=STATUS.HTTP_400_BAD_REQUEST)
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
