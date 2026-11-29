import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from inventory_management.manage_material_recieve.models import GoodsReceiptNote, GoodsReceiptNoteLineItem
from inventory_management.manage_material_recieve.utils.grn_utils import GRNUtils
from inventory_management.manage_material_recieve.serializers.grn_serializers import (
    GRNListSerializer, GRNDetailSerializer,
)
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class GRNViewSet(viewsets.ViewSet):
    """
    ViewSet for Goods Receipt Note lifecycle management.

    Endpoints:
        GET    /fetch/                   – list GRNs (filterable)
        GET    /{id}/detail/             – full GRN detail
        GET    /transport-rate/          – derived transport exchange rate (read-only)
        POST   /create/                  – create DRAFT GRN
        PATCH  /{id}/update/             – update DRAFT GRN header
        DELETE /{id}/delete/             – delete DRAFT GRN
        POST   /{id}/lines/add/          – add line item to DRAFT GRN
        PATCH  /{id}/lines/{line_id}/update/ – update line item
        DELETE /{id}/lines/{line_id}/delete/ – remove line item
        POST   /{id}/submit-approval/    – DRAFT → PENDING_APPROVAL (signatory)
        POST   /{id}/reject/             – reject GRN (any pre-approved status)
        POST   /{id}/reverse/            – reverse APPROVED GRN

    Receive-to-quarantine flow: an approved GRN receives goods into the QUARANTINE
    stock bucket; quality control then runs as a separate QC Inspection document
    against the approved GRN (see inventory_management.quality_control).
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return GRNUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    def _get_grn(self, pk):
        try:
            return GoodsReceiptNote.objects.select_related(
                'purchase_order__supplier', 'purchase_order__purchaser',
                'requisition',
                'warehouse', 'received_by', 'inspected_by',
                'approved_by', 'rejected_by', 'created_by',
                'journal_entry', 'purchase_payable',
            ).prefetch_related(
                'line_items__po_line_item__item',
                'line_items__item',
                'line_items__requisition_line__requisition_item',
            ).get(pk=pk), None
        except GoodsReceiptNote.DoesNotExist:
            return None, 'Goods Receipt Note not found.'

    def _get_line(self, grn, line_id):
        try:
            return grn.line_items.select_related(
                'po_line_item__item', 'item', 'requisition_line__requisition_item',
            ).get(pk=line_id), None
        except GoodsReceiptNoteLineItem.DoesNotExist:
            return None, 'GRN line item not found.'
    
    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=False, methods=['GET'], url_path='utils',permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            utils = self.utils._utility_information()
            return Response(utils,status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('Error fetching utility information for GRN: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=False, methods=['GET'], url_path='transport-rate', permission_classes=[IsAuthenticated])
    def transport_rate(self, request):
        """GET ?company_id=&currency_id=&receive_date= → derived transport exchange rate."""
        return self.utils.transport_rate_preview(request.query_params)

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch_grns(self, request):
        """
        List GRNs. Query params: status, purchase_order, warehouse, date_from, date_to, is_reversed
        """
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'purchase_order': request.query_params.get('purchase_order'),
                'requisition': request.query_params.get('requisition'),
                'warehouse': request.query_params.get('warehouse'),
                'supplier': request.query_params.get('supplier'),
                'challan': request.query_params.get('challan'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'is_reversed': request.query_params.get('is_reversed'),
                'search': request.query_params.get('search')
            }.items() if v is not None}

            # Convert is_reversed string to bool
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'

            queryset = self.utils.fetch_grns(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(GRNListSerializer(page, many=True).data)

            return Response({'results': GRNListSerializer(queryset, many=True).data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('fetch_grns failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch GRN lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': GRNDetailSerializer(grn,context={'request':request}).data})

    @require_hrm_permission('manage-meterials-received', 'view')
    @action(detail=True, methods=['GET'], url_path='material-issues',
            permission_classes=[IsAuthenticated])
    def material_issues(self, request, pk=None):
        """
        What has been consumed from the stock received on this GRN.

        Queried directly over the ORM and gated by this module's own permission, so
        viewing a GRN's consumption does not require `material-issue` grants.
        """
        from inventory_management.material_issue.utils.material_issue_consumption_query import (
            issues_for_grn,
        )
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            return Response({'data': issues_for_grn(grn)}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('GRN material-issues pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create ────────────────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'create')
    @action(detail=False, methods=['POST'], url_path='create',permission_classes=[IsAuthenticated])
    def create_grn(self, request):
        return self.utils.create_grn(request.data)

    @require_hrm_permission('manage-meterials-received', 'create')
    @action(detail=False, methods=['POST'], url_path='create-from-requisition',
            permission_classes=[IsAuthenticated])
    def create_from_requisition(self, request):
        """Create a DRAFT GRN receiving a requisition's GENERAL items straight into stock."""
        return self.utils.create_from_requisition(request.data)

    # ── Update ────────────────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update',permission_classes=[IsAuthenticated])
    def update_grn(self, request, pk=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_grn(grn, request.data)

    # ── Delete ────────────────────────────────────────────────────────────────
    
    @require_hrm_permission('manage-meterials-received', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete',permission_classes=[IsAuthenticated])
    def delete_grn(self, request, pk=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_grn(grn)

    # ── Line Item: Add ────────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'update')
    @action(detail=True, methods=['POST'], url_path='lines/add',permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(grn, request.data)

    # ── Line Item: Update ─────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'update')
    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update',permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self._get_line(grn, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(grn, line, request.data)

    # ── Line Item: Delete ─────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete',permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self._get_line(grn, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(grn, line)

    # ── Lifecycle: Submit for Approval ────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval',permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        """DRAFT → PENDING_APPROVAL (triggers signatory workflow)"""
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(grn)

    # ── Lifecycle: Reject ─────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject',permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        """Reject from DRAFT or PENDING_APPROVAL. Body: rejection_reason"""
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(grn, request.data)

    # ── Lifecycle: Reverse ────────────────────────────────────────────────────

    @require_hrm_permission('manage-meterials-received', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse',permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        """
        Reverse an APPROVED GRN. Undoes all stock, accounting, and PO effects atomically.
        Body: reversal_reason (required)
        """
        grn, error = self._get_grn(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(grn, request.data)
    
    @require_hrm_permission('manage-meterials-received', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-grn-history", permission_classes=[IsAuthenticated])
    def get_grn_history(self, request, pk=None):
        try:
            grn = GoodsReceiptNote.objects.select_related(
               'purchase_order','received_by','warehouse','transport_cost_currency',
               'inspected_by','approved_by','rejected_by','journal_entry','purchase_payable',
               'reversal_of'
            ).get(pk=pk)
            audit_history = get_object_audit_history(
                obj=grn,
                identifier_fields=build_identifier_fields(grn),
                label='Goods Receipt Note',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except GoodsReceiptNote.DoesNotExist:
            return Response(
                {'error': f"Goods Receipt Note not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Goods Receipt Note history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Goods Receipt Note history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Goods Receipt Note history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('manage-meterials-received', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-grn-model-history", permission_classes=[IsAuthenticated])
    def get_grn_model_history(self, request):
        try:
            history = get_model_class_history(model_class=GoodsReceiptNote,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Goods Receipt Note model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Goods Receipt Note model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Goods Receipt Note model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('manage-meterials-received', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            good_receipt_note_line_item = GoodsReceiptNoteLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=good_receipt_note_line_item,
                identifier_fields=build_identifier_fields(good_receipt_note_line_item),
                label='Goods Receipt Note Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except GoodsReceiptNoteLineItem.DoesNotExist:
            return Response({'error': f'Goods Receipt Note Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Goods Receipt Note Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('manage-meterials-received', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=GoodsReceiptNoteLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Goods Receipt Note Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
