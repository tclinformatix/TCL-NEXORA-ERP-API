import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from snapshot.models import CompanyModelSnapShot

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.cash_forecasting.models import CashForecast
from accounting.cash_forecasting.utils.forecast_service import CashForecastService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class CashForecastViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def _service(self):
        return CashForecastService()

    @require_hrm_permission('cash-management', 'generate')
    @action(detail=False, methods=['POST'], url_path='generate')
    def generate(self, request):
        try:
            company = scoped_get(request, CompanyModelSnapShot, pk=request.data['company'])
            forecast = self._service.generate(
                company, request.data.get('horizon', 'MONTHLY'), request.data.get('as_of'),
                get_acting_employee(request))
            return Response({'id': str(forecast.pk), 'summary': self._service.summary(forecast)},
                            status=STATUS.HTTP_201_CREATED)
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('cash-management', 'view')
    @action(detail=True, methods=['GET'], url_path='summary')
    def summary(self, request, pk=None):
        try:
            forecast = scoped_queryset(request, CashForecast, CashForecast.objects.prefetch_related('lines')).get(pk=pk)
            return Response(self._service.summary(forecast))
        except CashForecast.DoesNotExist:
            return Response({'error': 'Forecast not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
