import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from requisition_management.pagination import CustomPageNumberPagination

from procurement.vendor_bill.utils.vendor_bill_request_utils import VendorBillRequestUtils
from procurement.vendor_bill.serializers.vendor_bill_serializers import (
    VendorBillListSerializer, VendorBillDetailSerializer,
)

logger = logging.getLogger(__name__)


class VendorBillViewSet(viewsets.ViewSet):
    """
    ViewSet for Vendor Bill / GRNI (three-way match → real Accounts Payable).

    Endpoints (under /procurement/vendor-bill/):
        GET  /fetch/                 – list bills (filterable)
        GET  /billable-grns/         – GRN lines available to bill
        GET  /{id}/detail/           – full bill detail + lines
        POST /create/                – create a DRAFT bill from GRN lines
        PUT  /{id}/update/           – edit a DRAFT bill
        GET  /{id}/match/            – three-way match statistics
        POST /{id}/submit-approval/  – DRAFT → PENDING_APPROVAL (blocks on EXCEPTION)
        POST /{id}/reject/           – reject (pre-posting)
        POST /{id}/reverse/          – POSTED → REVERSED
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return VendorBillRequestUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'status': request.query_params.get('status'),
                'match_status': request.query_params.get('match_status'),
                'supplier': request.query_params.get('supplier'),
                'purchase_order': request.query_params.get('purchase_order'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
            }.items() if v is not None}

            queryset = self.utils.fetch_bills(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    VendorBillListSerializer(page, many=True).data)
            return Response({'results': VendorBillListSerializer(queryset, many=True).data})
        except Exception as e:
            logger.error('vendor bill fetch failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='billable-grns',
            permission_classes=[IsAuthenticated])
    def billable_grns(self, request):
        params = {
            'supplier': request.query_params.get('supplier'),
            'purchase_order': request.query_params.get('purchase_order'),
        }
        return Response({'data': self.utils.billable_grns(params)})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='billable-landed-grns',
            permission_classes=[IsAuthenticated])
    def billable_landed_grns(self, request):
        params = {
            'supplier': request.query_params.get('supplier'),
            'purchase_order': request.query_params.get('purchase_order'),
        }
        return Response({'data': self.utils.billable_landed_grns(params)})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': VendorBillDetailSerializer(bill, context={'request': request}).data})

    @require_hrm_permission('vendor-bill', 'create')
    @action(detail=False, methods=['POST'], url_path='create',
            permission_classes=[IsAuthenticated])
    def create_bill(self, request):
        bill, error = self.utils.create_bill(request.data)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_400_BAD_REQUEST)
        return Response(
            {'message': f'Vendor Bill {bill.bill_no} created.',
             'data': VendorBillDetailSerializer(bill).data},
            status=STATUS.HTTP_201_CREATED,
        )

    @require_hrm_permission('vendor-bill', 'update')
    @action(detail=True, methods=['PUT'], url_path='update',
            permission_classes=[IsAuthenticated])
    def update_bill(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        updated, err = self.utils.update_bill(bill, request.data)
        if err:
            return Response({'error': err}, status=STATUS.HTTP_400_BAD_REQUEST)
        return Response({'message': f'Vendor Bill {updated.bill_no} updated.',
                         'data': VendorBillDetailSerializer(updated).data})

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=True, methods=['GET'], url_path='match',
            permission_classes=[IsAuthenticated])
    def match(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.match(bill)

    @require_hrm_permission('vendor-bill', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval',
            permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(bill)

    @require_hrm_permission('vendor-bill', 'reject')
    @action(detail=True, methods=['POST'], url_path='reject',
            permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(bill, request.data)

    @require_hrm_permission('vendor-bill', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse',
            permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        bill, error = self.utils.get_detail(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(bill, request.data)
