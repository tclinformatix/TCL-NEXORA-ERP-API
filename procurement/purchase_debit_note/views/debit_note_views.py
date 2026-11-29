from django.core.exceptions import ValidationError as DjangoValidationError
import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from requisition_management.pagination import CustomPageNumberPagination

from procurement.purchase_debit_note.utils.debit_note_request_utils import DebitNoteRequestUtils
from procurement.purchase_debit_note.serializers.debit_note_serializers import (
    DebitNoteListSerializer, DebitNoteDetailSerializer,
)
from procurement.purchase_debit_note.models import ProcurementDebitNote, ProcurementDebitNoteLineItem
from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class ProcurementDebitNoteViewSet(viewsets.ViewSet):
    """
    ViewSet for supplier Debit Notes (purchase returns from QC rejection).

    Endpoints (under /procurement/debit-note/):
        GET  /fetch/                 – list debit notes (filterable)
        GET  /{id}/detail/           – full debit note detail
        POST /{id}/submit-approval/  – DRAFT → PENDING_APPROVAL (signatory)
        POST /{id}/reject/           – reject debit note (pre-posting)
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return DebitNoteRequestUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @require_hrm_permission('debit-note', 'view')
    @action(detail=False, methods=['GET'], url_path='utils',permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            data = self.utils.utility_information()
            return Response(data,status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception:
            return Response({'error':"Error while fetching utility information for debit note"},status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('debit-note', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id':request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'grn': request.query_params.get('grn'),
                'supplier': request.query_params.get('supplier'),
                'reason_type': request.query_params.get('reason_type'),
                'search':request.query_params.get('search')
            }.items() if v is not None}

            queryset = self.utils.fetch_debit_notes(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(DebitNoteListSerializer(page, many=True).data)
            return Response({'results': DebitNoteListSerializer(queryset, many=True).data})
        except Exception as e:
            logger.error('debit note fetch failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('debit-note', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': DebitNoteDetailSerializer(debit_note,context={'request':request}).data})

    @require_hrm_permission('debit-note', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval',permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(debit_note)

    @require_hrm_permission('debit-note', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject',permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        debit_note, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(debit_note, request.data)
    
    @require_hrm_permission('debit-note', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-debit-note-history", permission_classes=[IsAuthenticated])
    def get_debit_note_history(self, request, pk=None):
        try:
            grn = ProcurementDebitNote.objects.select_related(
               'company','grn','qc_inspection','purchase_order',
               'supplier','purchase_payable','journal_entry','ap_account'
            ).get(pk=pk)
            audit_history = get_object_audit_history(
                obj=grn,
                identifier_fields=build_identifier_fields(grn),
                label='Procurement Debit Note',
            )
            return Response(audit_history, status=STATUS.HTTP_200_OK)
        except ProcurementDebitNote.DoesNotExist:
            return Response(
                {'error': f"Procurement Debit Note not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Procurement Debit Note history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Procurement Debit Note history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Procurement Debit Note history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('debit-note', 'audit-view-model')
    @action(detail=False, methods=["GET"], url_path="get-debit-note-model-history", permission_classes=[IsAuthenticated])
    def get_debit_note_model_history(self, request):
        try:
            history = get_model_class_history(model_class=ProcurementDebitNote,request=request)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching Procurement Debit Note model history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error occurred while fetching Procurement Debit Note model history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error fetching Procurement Debit Note model history: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('debit-note', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            debit_note_line = ProcurementDebitNoteLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=debit_note_line,
                identifier_fields=build_identifier_fields(debit_note_line),
                label='Procurement Debit Note Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except ProcurementDebitNoteLineItem.DoesNotExist:
            return Response({'error': f'Procurement Debit Note Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Procurement Debit Note Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('debit-note', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=ProcurementDebitNoteLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Procurement Debit Note Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
