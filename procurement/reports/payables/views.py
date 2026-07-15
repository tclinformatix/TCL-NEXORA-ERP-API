import logging
from datetime import datetime

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status as STATUS
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

from .utils import PayablesReportUtils

logger = logging.getLogger(__name__)


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        raise ValidationError(f"Invalid date '{value}'. Expected YYYY-MM-DD.")


class PayablesReportViewSet(viewsets.ViewSet):
    """
    AP / VAT / AIT / GR-IR reporting for the procurement→accounting integration.

    Routes (mounted under /api/procurement/reports/payables-report/):
      GET ap-aging/?company=&as_of=&supplier=
      GET gr-ir/?company=&supplier=
      GET vat/?company=&date_from=&date_to=&supplier=
      GET ait/?company=&date_from=&date_to=&supplier=
    """

    @property
    def utils(self):
        return PayablesReportUtils(self.request)

    def _handle(self, fn):
        try:
            return Response(fn(), status=STATUS.HTTP_200_OK)
        except (ValidationError, DjangoValidationError) as e:
            message = flatten_error(e)
            logger.warning(f"Rejected payables report request: {message}")
            return Response({'error': message}, status=STATUS.HTTP_400_BAD_REQUEST)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error building payables report: {message}", exc_info=True)
            return Response(
                {'error': f"Error building payables report. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='ap-aging', permission_classes=[IsAuthenticated])
    def ap_aging(self, request):
        supplier = request.query_params.get('supplier')
        as_of = _parse_date(request.query_params.get('as_of'))
        return self._handle(lambda: self.utils.ap_aging(as_of=as_of, supplier_id=supplier))

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='gr-ir', permission_classes=[IsAuthenticated])
    def gr_ir(self, request):
        supplier = request.query_params.get('supplier')
        return self._handle(lambda: self.utils.gr_ir_reconciliation(supplier_id=supplier))

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='vat', permission_classes=[IsAuthenticated])
    def vat(self, request):
        supplier = request.query_params.get('supplier')
        date_from = _parse_date(request.query_params.get('date_from'))
        date_to = _parse_date(request.query_params.get('date_to'))
        return self._handle(lambda: self.utils.vat_report(date_from=date_from, date_to=date_to, supplier_id=supplier))

    @require_hrm_permission('vendor-bill', 'view')
    @action(detail=False, methods=['GET'], url_path='ait', permission_classes=[IsAuthenticated])
    def ait(self, request):
        supplier = request.query_params.get('supplier')
        date_from = _parse_date(request.query_params.get('date_from'))
        date_to = _parse_date(request.query_params.get('date_to'))
        return self._handle(lambda: self.utils.ait_report(date_from=date_from, date_to=date_to, supplier_id=supplier))
