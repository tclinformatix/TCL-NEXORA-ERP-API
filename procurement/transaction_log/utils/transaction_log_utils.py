import logging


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


