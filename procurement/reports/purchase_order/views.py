import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from .utils import ExportPurchaseOrderUtils

logger = logging.getLogger(__name__)


class PurchaseOrderExportViewSet(viewsets.ViewSet):

    @property
    def export_purchase_order_utils(self):
        return ExportPurchaseOrderUtils(self.request)

    @require_hrm_permission('purchase-order', 'export')
    @action(detail=False, methods=['GET'], url_path='pdf', permission_classes=[IsAuthenticated])
    def export_purchase_order_pdf(self, request):
        try:
            purchase_order_pk = request.query_params.get('purchase_order_id')
            if not purchase_order_pk:
                raise ValidationError("Purchase Order ID is required")
            return self.export_purchase_order_utils.generate_pdf(purchase_order_pk)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning(f"Rejected purchase order pdf export: {message}")
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting purchase order pdf: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting purchase order pdf. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('purchase-order', 'excel_export')
    @action(detail=False, methods=['GET'], url_path='excel', permission_classes=[IsAuthenticated])
    def export_purchase_order_excel(self, request):
        try:
            purchase_order_pk = request.query_params.get('purchase_order_id')
            if not purchase_order_pk:
                raise ValidationError("Purchase Order ID is required")
            return self.export_purchase_order_utils.generate_excel(purchase_order_pk)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning(f"Rejected purchase order excel export: {message}")
            return Response(
                {'error': message},
                status=STATUS.HTTP_400_BAD_REQUEST
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error exporting purchase order excel: {message}", exc_info=True)
            return Response(
                {'error': f"Error exporting purchase order excel. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
