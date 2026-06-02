import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from authentication.user_handler import UserHandler
from requisition_management.pagination import CustomPageNumberPagination
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

from procurement.purchase_payable.models import (
    PurchasePayableRecord, ProcurementAccountingConfig,
)
from procurement.purchase_payable.serializers.payable_serializers import (
    PurchasePayableListSerializer, PurchasePayableDetailSerializer,
    ProcurementAccountingConfigSerializer,
)

logger = logging.getLogger(__name__)


class PurchasePayableViewSet(viewsets.ViewSet):
    """
    Read-only view of system-created purchase payable records.

    Endpoints:
        GET /fetch/           – list payable records
        GET /{id}/detail/     – full detail with line items
    """

    pagination_class = CustomPageNumberPagination

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_payables(self, request):
        """
        Query params: status, supplier, purchase_order, date_from, date_to
        """
        try:
            qs = PurchasePayableRecord.objects.select_related(
                'supplier', 'grn', 'purchase_order', 'currency',
            ).order_by('-created_at')

            if request.query_params.get('status'):
                qs = qs.filter(status=request.query_params['status'])
            if request.query_params.get('supplier'):
                qs = qs.filter(supplier_id=request.query_params['supplier'])
            if request.query_params.get('purchase_order'):
                qs = qs.filter(purchase_order_id=request.query_params['purchase_order'])
            if request.query_params.get('date_from'):
                qs = qs.filter(created_at__date__gte=request.query_params['date_from'])
            if request.query_params.get('date_to'):
                qs = qs.filter(created_at__date__lte=request.query_params['date_to'])

            page = self.paginator.paginate_queryset(qs, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    PurchasePayableListSerializer(page, many=True).data
                )
            return Response({'results': PurchasePayableListSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('fetch_payables failed: %s', e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=True, methods=['GET'], url_path='detail',
            permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        try:
            payable = PurchasePayableRecord.objects.select_related(
                'supplier', 'grn', 'purchase_order', 'requisition',
                'ap_journal_entry', 'ap_account', 'currency', 'created_by',
            ).prefetch_related(
                'line_items__item', 'line_items__grn_line', 'line_items__po_line',
            ).get(pk=pk)
            return Response({'data': PurchasePayableDetailSerializer(payable).data})
        except PurchasePayableRecord.DoesNotExist:
            return Response({'error': 'Payable record not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('get_payable_detail pk=%s failed: %s', pk, e, exc_info=True)
            return Response({'error': str(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class ProcurementAccountingConfigViewSet(viewsets.ViewSet):
    """
    Setup and view the company-level Procurement Accounting Config.
    This config stores the default AP account and GRN journal.

    Endpoints:
        GET  /fetch/   – get current config for the user's company
        POST /setup/   – create or update config
    """

    def _get_company(self, request):
        try:
            user_data = UserHandler(request).prepare_user_data(request.user)
            employee_id = user_data.get('user_id')
            if employee_id:
                snapshot = EmployeeModelSnapshot.objects.filter(
                    employee_id=employee_id
                ).order_by('-created_at').first()
                if snapshot:
                    return CompanyModelSnapShot.objects.filter(
                        reference_id=snapshot.company_reference_id
                    ).first()
        except Exception:
            pass
        return None

    @action(detail=False, methods=['GET'], url_path='fetch',
            permission_classes=[IsAuthenticated])
    def fetch_config(self, request):
        company = self._get_company(request)
        if not company:
            return Response({'error': 'Could not determine company.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            config = ProcurementAccountingConfig.objects.select_related(
                'default_ap_account', 'default_grn_journal',
            ).get(company=company)
            return Response({'data': ProcurementAccountingConfigSerializer(config).data})
        except ProcurementAccountingConfig.DoesNotExist:
            return Response({'data': None, 'message': 'No procurement accounting config set for this company.'})

    @action(detail=False, methods=['POST'], url_path='setup',
            permission_classes=[IsAuthenticated])
    def setup_config(self, request):
        """
        Create or update the Procurement Accounting Config.
        Body:
            default_ap_account_id  (uuid, required) — Accounts Payable GL account (LIABILITY)
            default_grn_journal_id (uuid, optional) — PURCHASE category journal for GRN entries
        """
        company = self._get_company(request)
        if not company:
            return Response({'error': 'Could not determine company.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        ap_account_id = request.data.get('default_ap_account_id')
        if not ap_account_id:
            return Response({'error': 'default_ap_account_id is required.'}, status=STATUS.HTTP_400_BAD_REQUEST)

        try:
            from accounting.models import Account, Journal
            ap_account = Account.objects.get(pk=ap_account_id)
        except Account.DoesNotExist:
            return Response({'error': 'AP account not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        grn_journal = None
        grn_journal_id = request.data.get('default_grn_journal_id')
        if grn_journal_id:
            try:
                from accounting.models import Journal
                grn_journal = Journal.objects.get(pk=grn_journal_id)
            except Journal.DoesNotExist:
                return Response({'error': 'GRN journal not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

        config, created = ProcurementAccountingConfig.objects.update_or_create(
            company=company,
            defaults={
                'default_ap_account': ap_account,
                'default_grn_journal': grn_journal,
            },
        )
        action_word = 'created' if created else 'updated'
        return Response({
            'message': f'Procurement accounting config {action_word}.',
            'data': ProcurementAccountingConfigSerializer(config).data,
        }, status=STATUS.HTTP_201_CREATED if created else STATUS.HTTP_200_OK)
