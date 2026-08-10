import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.quotation.models import SupplierQuotationComparison
from procurement.rfq.utils.quotation_comparison_utils import QuotationComparisonUtils
from procurement.rfq.serializers.quotation_comparison_serializers import (
    ComparisonListSerializer,
    ComparisonDetailSerializer,
)
from django.db import DatabaseError
from audit.utils import get_model_class_history
from system_manager.error_flattener import flatten_error
logger = logging.getLogger(__name__)


class QuotationComparisonViewSet(viewsets.ViewSet):
    """
    ViewSet for Supplier Quotation Comparison (Comparative Statement) management.

    Endpoints:
        GET    /fetch/                      – list with filters + pagination
        GET    /{id}/detail/                – full CS with grid + line awards
        POST   /create/                     – create CS for a published RFQ
        POST   /{id}/award-line/            – set/clear award for a single RFQ line
        POST   /{id}/award-all-to-supplier/ – award all lines to one supplier (shortcut)
        POST   /{id}/submit/                – DRAFT → PENDING_APPROVAL
        POST   /{id}/approve/               – PENDING_APPROVAL → APPROVED (triggers PO generation)
        POST   /{id}/reject/                – PENDING_APPROVAL → REJECTED
        POST   /{id}/re-draft/              – REJECTED → DRAFT
        POST   /{id}/cancel/                – cancel CS (DRAFT or PENDING_APPROVAL)
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return QuotationComparisonUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    def _get_comparison(self, pk):
        try:
            return SupplierQuotationComparison.objects.select_related(
                'rfq', 'created_by', 'approved_by', 'rejected_by', 'last_updated_by',
            ).prefetch_related(
                'compared_quotations__supplier',
                'line_awards__rfq_line_item',
                'line_awards__awarded_quotation_line__supplier_quotation__supplier',
            ).get(pk=pk), None
        except SupplierQuotationComparison.DoesNotExist:
            return None, 'Comparative Statement not found.'

    # ── List ──────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',permission_classes=[IsAuthenticated])
    def fetch_comparisons(self, request):
        """
        List Comparative Statements.

        Query params:
            rfq     – UUID of RFQ
            status  – DRAFT | PENDING_APPROVAL | APPROVED | REJECTED | CANCELLED
            date_from / date_to
        """
        try:
            params = {k: v for k, v in {
                'company_id':request.query_params.get('company_id'),
                'rfq': request.query_params.get('rfq'),
                'status': request.query_params.get('status'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'search': request.query_params.get('search')
            }.items() if v is not None}

            queryset = self.utils.fetch_comparisons(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                serializer = ComparisonListSerializer(page, many=True)
                return self.paginator.get_paginated_response(serializer.data)

            serializer = ComparisonListSerializer(queryset, many=True)
            return Response({'results': serializer.data}, status=STATUS.HTTP_200_OK)

        except Exception as e:
            logger.error('fetch_comparisons failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Detail ────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        """Return full CS detail with comparison grid and per-line awards."""
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)

        try:
            serializer = ComparisonDetailSerializer(cs,context = {'request':request})
            return Response({'data': serializer.data}, status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('CS detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    # ── Create ────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'create')
    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_comparison(self, request):
        """
        Create a Comparative Statement for a published RFQ.
        Auto-creates one ComparisonLineAward per RFQ line (all null initially).

        Body:
            rfq_id                   (uuid, required)
            compared_quotation_ids   (list[uuid], required — all must be SUBMITTED SQs)
            recommendation_notes     (string, optional)
        """
        return self.utils.create_comparison(request.data)

    # ── Award Line ────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'update')
    @action(detail=True, methods=['POST'], url_path='award-line',
            permission_classes=[IsAuthenticated])
    def award_line(self, request, pk=None):
        """
        Set or clear the award for a specific RFQ line item within the CS.
        CS must be DRAFT.

        Body:
            rfq_line_item_id         (uuid, required)
            awarded_quotation_line_id (uuid | null) — null = clear the award
            award_notes              (string, optional)
        """
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.award_line(pk, request.data)

    # ── Award All to Supplier ─────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'update')
    @action(detail=True, methods=['POST'], url_path='award-all-to-supplier',
            permission_classes=[IsAuthenticated])
    def award_all_to_supplier(self, request, pk=None):
        """
        Shortcut: award ALL RFQ lines to a single supplier.
        CS must be DRAFT. Uses that supplier's quotation lines.

        Body:
            supplier_quotation_id  (uuid, required)
            award_notes            (string, optional)
        """
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.award_all_to_supplier(pk, request.data)

    # ── Submit ────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit',
            permission_classes=[IsAuthenticated])
    def submit(self, request, pk=None):
        """Transition CS DRAFT → PENDING_APPROVAL (requires ≥1 non-null award)."""
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_comparison(cs)

    # ── Approve ───────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'approve')
    @action(detail=True, methods=['POST'], url_path='approve',
            permission_classes=[IsAuthenticated])
    def approve(self, request, pk=None):
        """
        Transition CS PENDING_APPROVAL → APPROVED.
        ALL lines must be awarded. Triggers multi-PO generation grouped by supplier.
        """
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.approve_comparison(cs)

    # ── Reject ────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject',
            permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        """
        Transition CS PENDING_APPROVAL → REJECTED.

        Body:
            rejection_reason  (string, required)
        """
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        rejection_reason = request.data.get('rejection_reason', '')
        return self.utils.reject_comparison(cs, rejection_reason)

    # ── Re-draft ──────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'create')
    @action(detail=True, methods=['POST'], url_path='re-draft',
            permission_classes=[IsAuthenticated])
    def re_draft(self, request, pk=None):
        """Transition CS REJECTED → DRAFT (allows updating awards before re-submission)."""
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.redraft_comparison(cs)

    # ── Cancel ────────────────────────────────────────────────────────────────

    @require_hrm_permission('comparative-statement', 'cancel')
    @action(detail=True, methods=['POST'], url_path='cancel',
            permission_classes=[IsAuthenticated])
    def cancel(self, request, pk=None):
        """Cancel a DRAFT or PENDING_APPROVAL Comparative Statement."""
        cs, error = self._get_comparison(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.cancel_comparison(cs)
    
    @require_hrm_permission('comparative-statement', 'audit-view')
    @action(detail=True, methods=["GET"], url_path="get-comparision-history", permission_classes=[IsAuthenticated])
    def get_comparision_history(self, request, pk=None):
        try:
            audit_history = self.utils.get_comparison_history(pk)
            return Response(audit_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Comparision history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Comparision history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in getting Comparision history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_hrm_permission('comparative-statement', 'audit-view-model')
    @action(detail=False,methods=['GET'],url_path='get-comparision-model-history', permission_classes=[IsAuthenticated])
    def get_comparision_model_history(self,request):
        try:
            model_history = get_model_class_history(model_class=SupplierQuotationComparison,request=request)
            return Response(model_history,status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in getting Comparision model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Comparision model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get Comparision model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
