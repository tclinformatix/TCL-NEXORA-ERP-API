from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError
from django.db import DatabaseError

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission, require_any_permission
from system_manager.error_flattener import flatten_error
from requisition_management.models import Requisition
from requisition_management.utils.requisition_utils import RequisitionUtils
from requisition_management.serializers.requisition_serializers import RequisitionListSerializer
from requisition_management.pagination import CustomPageNumberPagination
from audit.utils import get_model_class_history
import logging

logger = logging.getLogger(__name__)


def _flatten_validation_error(e):
    """Flatten validation errors into a readable string"""
    if hasattr(e, "message_dict") and e.message_dict:
        parts = []
        for field, msgs in e.message_dict.items():
            joined = "; ".join(str(m) for m in msgs)
            parts.append(f"{field}: {joined}")
        return " | ".join(parts)
    if hasattr(e, "messages"):
        return " ".join(str(m) for m in e.messages)
    if hasattr(e, "detail"):
        if isinstance(e.detail, dict):
            parts = []
            for field, msgs in e.detail.items():
                if isinstance(msgs, list):
                    joined = "; ".join(str(m) for m in msgs)
                else:
                    joined = str(msgs)
                parts.append(f"{field}: {joined}")
            return " | ".join(parts)
        return str(e.detail)
    return str(e)


class RequisitionViewSet(viewsets.ViewSet):
    """ViewSet for Requisition CRUD operations"""
    
    pagination_class = CustomPageNumberPagination
    
    @property
    def requisition_utils(self):
        return RequisitionUtils(self.request)
    
    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_any_permission([('requisition-list', 'view'), ('approved-requisitions', 'view')])
    @action(detail=False, methods=['GET'], url_path='fetch-requisitions', permission_classes=[IsAuthenticated])
    def fetch_requisitions(self, request):
        """
        Fetch all requisitions with filters and pagination.
        
        Query Parameters:
            - project: Filter by project code
            - cost_center: Filter by cost center ID
            - status: Filter by status (comma-separated for multiple)
            - priority: Filter by priority (comma-separated for multiple)
            - from_store: Filter by source warehouse ID
            - to_store: Filter by destination warehouse ID
            - requested_by: Filter by requester employee ID
            - created_by: Filter by creator employee ID
            - search: Search in requisition_no, description, remarks
            - date_from: Filter by created_at >= date (YYYY-MM-DD)
            - date_to: Filter by created_at <= date (YYYY-MM-DD)
            - required_by_from: Filter by required_by_date >= date
            - required_by_to: Filter by required_by_date <= date
            - raised_for_po: Filter by raised_for_purchase_order (true/false)
            - approval_date_from: Filter by requisition_approval_date >= date (YYYY-MM-DD)
            - approval_date_to: Filter by requisition_approval_date <= date (YYYY-MM-DD)
            - page: Page number
            - page_size: Items per page (max 100)
        """
        try:
            # Collect filter params
            params = {
                'project': request.query_params.get('project'),
                'cost_center': request.query_params.get('cost_center'),
                'status': request.query_params.get('status'),
                'priority': request.query_params.get('priority'),
                'from_store': request.query_params.get('from_store'),
                'to_store': request.query_params.get('to_store'),
                'requested_by': request.query_params.get('requested_by'),
                'created_by': request.query_params.get('created_by'),
                'search': request.query_params.get('search'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'required_by_from': request.query_params.get('required_by_from'),
                'required_by_to': request.query_params.get('required_by_to'),
                'raised_for_po': request.query_params.get('raised_for_po'),
                'approval_date_from': request.query_params.get('approval_date_from'),
                'approval_date_to': request.query_params.get('approval_date_to'),
            }
            # Remove None values
            params = {k: v for k, v in params.items() if v is not None}
            
            queryset = self.requisition_utils.fetch_requisitions(params)
            statistics = self.requisition_utils.get_fetch_statistics(queryset)

            # Paginate
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = RequisitionListSerializer(page, many=True)
                response = self.paginator.get_paginated_response(serializer.data)
                response.data['statistics'] = statistics
                return response

            serializer = RequisitionListSerializer(queryset, many=True)
            return Response(
                {'statistics': statistics, 'results': serializer.data},
                status=STATUS.HTTP_200_OK,
            )
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching requisitions: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching requisitions. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='material-issues',
            permission_classes=[IsAuthenticated])
    def material_issues(self, request, pk=None):
        """
        Material issues raised to fulfil this requisition, plus per-line fulfilment.

        Queried directly over the ORM and gated by `requisition-list`, so a requisition
        viewer does not additionally need `material-issue` grants.
        """
        from inventory_management.material_issue.utils.material_issue_consumption_query import (
            issues_for_requisition,
        )
        from requisition_management.models import Requisition
        try:
            requisition = Requisition.objects.get(pk=pk)
        except (Requisition.DoesNotExist, DjangoValidationError, ValueError):
            return Response({'error': 'Requisition not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            return Response({'data': issues_for_requisition(requisition)}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Requisition material-issues pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='stock-transfers',
            permission_classes=[IsAuthenticated])
    def stock_transfers(self, request, pk=None):
        """
        Stock transfers delivering against this requisition, plus per-line transfer
        fulfilment. Gated by `requisition-list` so a requisition viewer needs no
        `stock-transfer` grants (mirrors the material-issues endpoint above).
        """
        from inventory_management.stock_transfer.utils.stock_transfer_utils import (
            StockTransferUtils,
        )
        from requisition_management.models import Requisition
        try:
            requisition = Requisition.objects.get(pk=pk)
        except (Requisition.DoesNotExist, DjangoValidationError, ValueError):
            return Response({'error': 'Requisition not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            data = StockTransferUtils(request).transfers_for_requisition(str(requisition.pk))
            return Response({'data': data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Requisition stock-transfers pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='purchase-orders',
            permission_classes=[IsAuthenticated])
    def purchase_orders(self, request, pk=None):
        """
        Purchase orders raised against this requisition, plus per-line procurement progress.

        Resolved through `PurchaseOrderLineItems.tagged_requisition_line` and gated by
        `requisition-list`, so a requisition viewer needs no `purchase-order` grants
        (mirrors the material-issues / stock-transfers endpoints above).
        """
        from requisition_management.utils.procurement_link import (
            purchase_orders_for_requisition,
        )
        from requisition_management.models import Requisition
        try:
            requisition = Requisition.objects.get(pk=pk)
        except (Requisition.DoesNotExist, DjangoValidationError, ValueError):
            return Response({'error': 'Requisition not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            return Response({'data': purchase_orders_for_requisition(requisition)},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Requisition purchase-orders pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='get-requisition', permission_classes=[IsAuthenticated])
    def get_requisition_detail(self, request, pk=None):
        """Get detailed information about a specific requisition"""
        try:
            data = self.requisition_utils.get_requisition_detail(requisition_id=pk)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': msg},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching requisition: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='get-by-number/(?P<requisition_no>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_requisition_by_number(self, request, requisition_no=None):
        """Get requisition by requisition number"""
        try:
            data = self.requisition_utils.get_requisition_by_no(requisition_no=requisition_no)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching requisition by number: {requisition_no}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'create')
    @action(detail=False, methods=['POST'], url_path='create-requisition', permission_classes=[IsAuthenticated])
    def create_requisition(self, request):
        """Create a new requisition (in DRAFT status)"""
        try:
            payload = request.data.copy()
            data = self.requisition_utils.create_requisition(payload)
            return Response(data, status=STATUS.HTTP_201_CREATED)
            
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except DjangoValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error creating requisition: {message}", exc_info=True)
            return Response(
                {'error': f"Error creating requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update-requisition', permission_classes=[IsAuthenticated])
    def update_requisition(self, request, pk=None):
        """Update an existing requisition"""
        try:
            requisition = Requisition.objects.select_related(
                'project', 'cost_center', 'from_store', 'to_store',
                'requested_by', 'created_by'
            ).get(id=pk)
            
            payload = request.data.copy()
            is_updated, message, data = self.requisition_utils.update_requisition(requisition, payload)
            
            if is_updated:
                return Response(data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except Requisition.DoesNotExist:
            return Response(
                {'error': f"Requisition not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ValidationError as e:
            msg = _flatten_validation_error(e)
            return Response(
                {'error': f"Validation error. {msg}"},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error updating requisition: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error updating requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-requisition', permission_classes=[IsAuthenticated])
    def delete_requisition(self, request, pk=None):
        """Delete a requisition (only DRAFT status)"""
        try:
            requisition = Requisition.objects.get(id=pk)
            is_deleted, message = self.requisition_utils.delete_requisition(requisition)
            
            if is_deleted:
                return Response(
                    {'message': message},
                    status=STATUS.HTTP_200_OK
                )
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except Requisition.DoesNotExist:
            return Response(
                {'error': f"Requisition not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except ProtectedError:
            return Response(
                {'error': "Cannot delete requisition. It has protected references."},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error deleting requisition: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error deleting requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-requisition', permission_classes=[IsAuthenticated])
    def submit_requisition(self, request, pk=None):
        """Submit a requisition (DRAFT -> SUBMITTED)"""
        try:
            requisition = Requisition.objects.select_related(
                'project', 'cost_center'
            ).prefetch_related('line_items').get(id=pk)
            
            success, message, data, warnings = self.requisition_utils.submit_requisition(requisition)
            
            if success:
                response_data = {
                    'message': message,
                    'data': data
                }
                if warnings:
                    response_data['warnings'] = warnings
                return Response(response_data, status=STATUS.HTTP_200_OK)
            
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
            
        except Requisition.DoesNotExist:
            return Response(
                {'error': f"Requisition not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error submitting requisition: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error submitting requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'update')
    @action(detail=True, methods=['POST'], url_path='reopen-requisition', permission_classes=[IsAuthenticated])
    def reopen_requisition(self, request, pk=None):
        """Reopen a REJECTED requisition for revision (REJECTED -> DRAFT)."""
        try:
            requisition = Requisition.objects.select_related(
                'project', 'cost_center'
            ).prefetch_related('line_items').get(id=pk)

            success, message, data = self.requisition_utils.reopen_requisition(requisition)

            if success:
                return Response({'message': message, 'data': data}, status=STATUS.HTTP_200_OK)

            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)

        except Requisition.DoesNotExist:
            return Response(
                {'error': f"Requisition not found with ID: {pk}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error reopening requisition: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error reopening requisition. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    # Signatories open requisitions with view access; being the signatory whose approval is
    # pending is the real gate, checked by the service.
    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['POST'], url_path='adjust-line-quantities', permission_classes=[IsAuthenticated])
    def adjust_line_quantities(self, request, pk=None):
        """Signatory lowers line quantities during approval: {reason, lines: [{line_id, quantity}]}."""
        from requisition_management.utils.quantity_adjustment import RequisitionQuantityAdjustmentService
        from requisition_management.serializers.requisition_serializers import (
            RequisitionDetailSerializer, RequisitionLineQuantityAdjustmentSerializer,
        )
        try:
            requisition = Requisition.objects.get(id=pk)
            adjustments, warnings = RequisitionQuantityAdjustmentService(request).adjust(
                requisition, request.data.get('lines'), request.data.get('reason'))
            requisition.refresh_from_db()
            return Response({
                'message': f"{len(adjustments)} line quantit{'y' if len(adjustments) == 1 else 'ies'} adjusted.",
                'adjustments': RequisitionLineQuantityAdjustmentSerializer(adjustments, many=True).data,
                'warnings': warnings,
                'data': RequisitionDetailSerializer(requisition, context={'request': request}).data,
            }, status=STATUS.HTTP_200_OK)
        except Requisition.DoesNotExist:
            return Response({'error': f"Requisition not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        except DjangoValidationError as e:
            return Response({'error': _flatten_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error adjusting quantities on requisition {pk}. {message}", exc_info=True)
            return Response({'error': f"Error adjusting quantities. {message}"},
                            status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['GET'], url_path='quantity-adjustments', permission_classes=[IsAuthenticated])
    def quantity_adjustments(self, request, pk=None):
        """Every signatory quantity change on this requisition, oldest first."""
        from requisition_management.models import RequisitionLineQuantityAdjustment
        from requisition_management.serializers.requisition_serializers import RequisitionLineQuantityAdjustmentSerializer
        # Same visibility as the requisition's detail page (company + locations).
        try:
            visible = self.requisition_utils._get_base_queryset(any_company=True).filter(id=pk).exists()
        except DjangoValidationError as e:   # no company / locations for this user
            return Response({'error': _flatten_validation_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
        if not visible:
            return Response({'error': f"Requisition not found with ID: {pk}"}, status=STATUS.HTTP_404_NOT_FOUND)
        rows = (RequisitionLineQuantityAdjustment.objects
                .filter(requisition_id=pk)
                .select_related('line_item__requisition_item', 'line_item__unit'))
        return Response(RequisitionLineQuantityAdjustmentSerializer(rows, many=True).data, status=STATUS.HTTP_200_OK)

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=True, methods=['POST'], url_path='refresh-budget-snapshot', permission_classes=[IsAuthenticated])
    def refresh_budget_snapshot(self, request, pk=None):
        """Refresh budget snapshot fields on all line items (DRAFT only)."""
        try:
            requisition = Requisition.objects.prefetch_related('line_items').get(id=pk)
            success, message = self.requisition_utils.refresh_budget_snapshots(requisition)
            if success:
                return Response({'message': message}, status=STATUS.HTTP_200_OK)
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Requisition.DoesNotExist:
            return Response({'error': f'Requisition not found with ID: {pk}'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f'Error refreshing budget snapshot for requisition: {pk}. {message}', exc_info=True)
            return Response({'error': f'Error refreshing budget snapshot. {message}'}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('requisition-list', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_requisition_history(self, request, pk=None):
        """Get change history for a requisition"""
        try:
            data = self.requisition_utils.get_requisition_history(requisition_id=pk)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except ValidationError as e:
            return Response(
                {'error': str(e)},
                status=STATUS.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error fetching requisition history: {message}", exc_info=True)
            return Response(
                {'error': f"Database error. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching requisition history: {pk}. {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching history. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('requisition-list', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_requisition_model_history(self,request):
        try:
            requisition_model_history = get_model_class_history(model_class=Requisition,request=request)
            return Response(requisition_model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Requisition model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Requisition model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Requisition model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='get-summary', permission_classes=[IsAuthenticated])
    def get_requisitions_summary(self, request):
        """Get summary statistics for requisitions"""
        try:
            project_code = request.query_params.get('project')
            data = self.requisition_utils.get_requisitions_summary(project_code=project_code)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching requisitions summary: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching summary. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
