import logging

from rest_framework.response import Response
from rest_framework import status as STATUS

from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from snapshot.models import EmployeeModelSnapshot
from authentication.user_handler import UserHandler

from procurement.transaction_log.models import ProcurementTransactionLog, TransactionType

logger = logging.getLogger(__name__)


class TransactionLogUtils:
    """
    Static helper for creating ProcurementTransactionLog entries.

    All other procurement utility classes call TransactionLogUtils.log() after
    completing mutations. The method is intentionally silent — a logging failure
    must never roll back a procurement transaction.

    Usage:
        TransactionLogUtils.log(
            transaction_type=TransactionType.PO_SUBMITTED,
            description="PO TCL-PO-260527-3 submitted for approval",
            request=request,
            purchase_order=po_instance,
            raised_for_po=po_instance.requisition,
            metadata={'po_no': po_instance.po_no},
        )
    """

    def __init__(self, request):
        self.request = request
        self._user_access_service_utils = None

    @property
    def user_access_service_utils(self):
        if self._user_access_service_utils is None:
            self._user_access_service_utils = UserAccessServiceUtils(self.request)
        return self._user_access_service_utils

    def _get_employee_snapshot(self):
        """Return the EmployeeModelSnapshot for the currently authenticated user."""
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

    @staticmethod
    def _get_client_ip(request):
        """Extract client IP from request headers."""
        if request is None:
            return None
        try:
            x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
            if x_forwarded:
                return x_forwarded.split(',')[0].strip()
            return request.META.get('REMOTE_ADDR')
        except Exception:
            return None

    @staticmethod
    def log(
        transaction_type: str,
        description: str,
        request=None,
        raised_for_po=None,
        rfq=None,
        supplier_quotation=None,
        comparison=None,
        purchase_order=None,
        vendor_bill=None,
        metadata: dict = None,
        performed_by=None,
    ):
        """
        Create a ProcurementTransactionLog entry.

        This method silently swallows all exceptions — a logging failure must
        never roll back the surrounding @transaction.atomic block.

        Args:
            transaction_type: One of TransactionType choices.
            description: Human-readable summary of what happened.
            request: Django request (used to capture IP address and performer if performed_by omitted).
            raised_for_po: RequisitionRaisedForPO instance (optional).
            rfq: RequestForQuotation instance (optional).
            supplier_quotation: SupplierQuotation instance (optional).
            comparison: SupplierQuotationComparison instance (optional).
            purchase_order: PurchaseOrder instance (optional).
            metadata: Dict of extra context (PO numbers, statuses, supplier names, etc.).
            performed_by: EmployeeModelSnapshot of the actor (resolved from request if omitted).
        """
        try:
            ip = TransactionLogUtils._get_client_ip(request)

            # Resolve performer from request if not explicitly provided
            if performed_by is None and request is not None:
                try:
                    user_data = UserHandler(request).prepare_user_data(request.user)
                    employee_id = user_data.get('user_id')
                    if employee_id:
                        performed_by = EmployeeModelSnapshot.objects.filter(
                            employee_id=employee_id
                        ).order_by('-created_at').first()
                except Exception:
                    pass

            ProcurementTransactionLog.objects.create(
                transaction_type=transaction_type,
                description=description,
                raised_for_po=raised_for_po,
                rfq=rfq,
                supplier_quotation=supplier_quotation,
                comparison=comparison,
                purchase_order=purchase_order,
                vendor_bill=vendor_bill,
                performed_by=performed_by,
                ip_address=ip,
                metadata=metadata or {},
            )
        except Exception:
            logger.warning(
                'ProcurementTransactionLog creation failed silently.',
                exc_info=True
            )


class TransactionLogQueryUtils:
    """
    Query utilities for fetching and rendering transaction log entries.
    Used by TransactionLogViewSet.
    """

    def __init__(self, request):
        self.request = request
        self._user_access_service_utils = None

    @property
    def user_access_service_utils(self):
        if self._user_access_service_utils is None:
            self._user_access_service_utils = UserAccessServiceUtils(self.request)
        return self._user_access_service_utils

    def _get_base_queryset(self):
        return ProcurementTransactionLog.objects.select_related(
            'raised_for_po',
            'rfq',
            'supplier_quotation',
            'comparison',
            'purchase_order',
            'performed_by',
        )

    def fetch_logs(self, params):
        """Return a filtered queryset of transaction logs."""
        qs = self._get_base_queryset()

        if params.get('raised_for_po'):
            qs = qs.filter(raised_for_po_id=params['raised_for_po'])
        if params.get('rfq'):
            qs = qs.filter(rfq_id=params['rfq'])
        if params.get('supplier_quotation'):
            qs = qs.filter(supplier_quotation_id=params['supplier_quotation'])
        if params.get('comparison'):
            qs = qs.filter(comparison_id=params['comparison'])
        if params.get('purchase_order'):
            qs = qs.filter(purchase_order_id=params['purchase_order'])
        if params.get('transaction_type'):
            qs = qs.filter(transaction_type=params['transaction_type'])
        if params.get('date_from'):
            qs = qs.filter(performed_at__date__gte=params['date_from'])
        if params.get('date_to'):
            qs = qs.filter(performed_at__date__lte=params['date_to'])

        return qs.order_by('-performed_at')

    def get_procurement_chain(self, raised_for_po_id):
        """
        Return the full ordered timeline of all transaction log entries for a
        RequisitionRaisedForPO and its entire downstream chain
        (RFQs, SupplierQuotations, Comparisons, PurchaseOrders).
        """
        from django.db.models import Q
        from procurement.purchase_order.models import RequisitionRaisedForPO
        from procurement.quotation.models import (
            RequestForQuotation, SupplierQuotation, SupplierQuotationComparison
        )

        try:
            raised_for_po = RequisitionRaisedForPO.objects.get(pk=raised_for_po_id)
        except RequisitionRaisedForPO.DoesNotExist:
            return None, 'Requisition Raised for PO not found.'

        # Gather all related object IDs
        rfq_ids = list(
            RequestForQuotation.objects.filter(
                raised_requisition_for_po=raised_for_po
            ).values_list('id', flat=True)
        )
        po_ids = list(
            raised_for_po.purchase_orders.values_list('id', flat=True)
        )
        sq_ids = list(
            SupplierQuotation.objects.filter(rfq_id__in=rfq_ids).values_list('id', flat=True)
        )
        cs_ids = list(
            SupplierQuotationComparison.objects.filter(rfq_id__in=rfq_ids).values_list('id', flat=True)
        )

        chain_qs = self._get_base_queryset().filter(
            Q(raised_for_po=raised_for_po)
            | Q(rfq_id__in=rfq_ids)
            | Q(supplier_quotation_id__in=sq_ids)
            | Q(comparison_id__in=cs_ids)
            | Q(purchase_order_id__in=po_ids)
        ).order_by('performed_at')

        return chain_qs, None

    def utility_informations(self):
        """Return company context (mirrors pattern from other utils)."""
        try:
            company, companies = self.user_access_service_utils.get_user_company()
            return Response({
                'message': 'Utility information fetched successfully.',
                'data': {
                    'companies': [
                        {'id': c.id, 'company_name': str(c)} for c in companies
                    ]
                }
            }, status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response(
                {'error': flatten_error(e)},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )



