from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from procurement.purchase_order.models import RequisitionRaisedForPO
from procurement.purchase_order.utils.requisition_raised_for_po_utils import (
    RequisitionRaisedForPOUtils,
)
from procurement.purchase_order.serializers.requisition_raised_for_po_serializers import (
    RequisitionRaisedForPOListSerializer,
)
from requisition_management.pagination import CustomPageNumberPagination
from audit.utils import get_model_class_history
from django.db import DatabaseError
from system_manager.error_flattener import flatten_error

import logging

logger = logging.getLogger(__name__)


def _flatten_validation_error(e):
    if hasattr(e, 'message_dict') and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = '; '.join(str(m) for m in msgs)
            parts.append(f'{field}: {joined}')
        return ' | '.join(parts)
    if hasattr(e, 'messages'):
        return ' '.join(str(m) for m in e.messages)
    if hasattr(e, 'detail'):
        if isinstance(e.detail, dict):
            parts = []
            for field, msgs in e.detail.items():
                joined = '; '.join(str(m) for m in msgs) if isinstance(msgs, list) else str(msgs)
                parts.append(f'{field}: {joined}')
            return ' | '.join(parts)
        return str(e.detail)
    return str(e)


class RequisitionRaisedForPOViewSet(viewsets.ViewSet):
    """
    ViewSet for RequisitionRaisedForPO CRUD operations and status tracking.

    Endpoints:
        GET    /fetch/                 – list with filters + pagination
        GET    /{id}/detail/           – single record detail
        POST   /raise-for-po/          – raise entire req or selected line items
        PUT    /{id}/update/           – update remarks / line item selection (PENDING only)
        DELETE /{id}/delete/           – delete record (PENDING only)
        GET    /{id}/status-history/   – full audit + status timeline
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return RequisitionRaisedForPOUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator


    @require_hrm_permission('raised-requisitions-for-purchase', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch_raised_for_po(self, request):
        """
        Fetch all RequisitionRaisedForPO records with filters and pagination.

        Query Parameters:
            company_id   – user company id
            status       – comma-separated (PENDING, RFQ, PO_CREATED, PO_APPROVED, CANCELLED)
            requisition  – Requisition UUID
            date_from    – created_at >= date (YYYY-MM-DD)
            date_to      – created_at <= date (YYYY-MM-DD)
        """
        try:
            params = {k: v for k, v in {
                'company_id':request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'requisition': request.query_params.get('requisition'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'search': request.query_params.get('search')
            }.items() if v is not None}

            queryset = self.utils.fetch_raised_for_po(params)
            statistics = self.utils.get_fetch_statistics(queryset)

            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = RequisitionRaisedForPOListSerializer(page, many=True)
                response = self.paginator.get_paginated_response(serializer.data)
                response.data['statistics'] = statistics
                return response

            serializer = RequisitionRaisedForPOListSerializer(queryset, many=True)
            return Response(
                {'statistics': statistics, 'results': serializer.data},
                status=STATUS.HTTP_200_OK,
            )

        except (ValidationError, DjangoValidationError) as e:
            # A missing / inaccessible company is the caller's mistake, not a server fault.
            return Response(
                {'error': _flatten_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching raised-for-po records: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching records. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('raised-requisitions-for-purchase', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Get full detail of a specific RequisitionRaisedForPO record."""
        try:
            data = self.utils.get_raised_for_po_detail(pk=pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_validation_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except (ValueError, TypeError):
            return Response({'error': f"Record not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching detail pk={pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching record. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('raised-requisitions-for-purchase', 'create')
    @action(detail=False, methods=['POST'], url_path='raise-for-po', permission_classes=[IsAuthenticated])
    def raise_for_po(self, request):
        """
        Raise a requisition (or a selection of its line items) for PO.

        Request body:
            requisition_id  (string, required)  – UUID of the Requisition
            raise_entire    (bool, default true) – include all line items
            line_item_ids   (list of strings)    – required when raise_entire=false
            remarks         (string, optional)

        Business rules:
            • Requisition must be APPROVED.
            • Created record defaults to PENDING status.
            • Requisition.raised_for_purchase_order is set to True.
        """
        try:
            payload = dict(request.data)
            # DRF QueryDict wraps list values; unwrap line_item_ids if needed
            if isinstance(payload.get('line_item_ids'), list) and len(payload['line_item_ids']) == 1:
                # Check if the single element is itself a list (QueryDict edge-case)
                if not isinstance(payload['line_item_ids'][0], str):
                    payload['line_item_ids'] = payload['line_item_ids'][0]

            data = self.utils.raise_for_po(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)

        except (ValidationError, DjangoValidationError) as e:
            msg = _flatten_validation_error(e)
            return Response({'error': f"Validation error. {msg}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error raising for PO: {message}", exc_info=True)
            return Response(
                {'error': f"Error raising for PO. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('raised-requisitions-for-purchase', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_raised_for_po(self, request, pk=None):
        """
        Update a RequisitionRaisedForPO record. Only allowed while PENDING.

        Request body:
            remarks        (string, optional)
            line_item_ids  (list of strings, optional) – replaces current M2M selection
        """
        try:
            instance = RequisitionRaisedForPO.objects.select_related(
                'requisition_no', 'created_by'
            ).prefetch_related('requisition_line_items').get(pk=pk)

            payload = dict(request.data)
            success, message, data = self.utils.update_raised_for_po(instance, payload)

            if success:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except RequisitionRaisedForPO.DoesNotExist:
            return Response(
                {'error': f"Record not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except (ValidationError, DjangoValidationError) as e:
            msg = _flatten_validation_error(e)
            return Response({'error': f"Validation error. {msg}"}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating record pk={pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Error updating record. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('raised-requisitions-for-purchase', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_raised_for_po(self, request, pk=None):
        """
        Delete a RequisitionRaisedForPO record. Only allowed while PENDING.
        Automatically removes the raised_for_purchase_order flag from the parent
        requisition when no other raise records remain.
        """
        try:
            instance = RequisitionRaisedForPO.objects.select_related(
                'requisition_no'
            ).get(pk=pk)
            success, message = self.utils.delete_raised_for_po(instance)

            if success:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except RequisitionRaisedForPO.DoesNotExist:
            return Response(
                {'error': f"Record not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND,
            )
        except ProtectedError:
            return Response(
                {'error': 'Cannot delete this record — it has protected references.'},
                status=STATUS.HTTP_400_BAD_REQUEST,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting record pk={pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting record. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('raised-requisitions-for-purchase', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='status-history', permission_classes=[IsAuthenticated])
    def get_status_history(self, request, pk=None):
        """
        Return the full audit history and a dedicated status_timeline for a record.

        Response includes:
            current_status   – human-readable current status
            status_timeline  – ordered list of every status transition:
                               { timestamp, changed_by, from_status, to_status, ip_address }
            history          – full CRUDLog entries with changes_made details
        """
        try:
            data = self.utils.get_status_history(pk=pk)
            return Response(data, status=STATUS.HTTP_200_OK)

        except (ValidationError, DjangoValidationError) as e:
            return Response({'error': _flatten_validation_error(e)}, status=STATUS.HTTP_404_NOT_FOUND)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching status history pk={pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Database error. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching status history pk={pk}: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )
        
    @require_hrm_permission('raised-requisitions-for-purchase', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-requisition-raised-for-po-model-history', permission_classes=[IsAuthenticated])
    def get_requisition_raised_for_po_model_history(self,request):
        try:
            model_history = get_model_class_history(model_class=RequisitionRaisedForPO,request=request)
            return Response(model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Requisition Raised for PO history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Requisition Raised for PO history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Requisition Raised for PO history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
