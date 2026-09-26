import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from snapshot.models import CompanyModelSnapShot

from accounting.bank_management.utils.request_context import get_acting_employee
from accounting.fx_management.models import RevaluationRun
from accounting.fx_management.serializers.fx_serializers import RevaluationRunSerializer
from accounting.fx_management.utils.fx_revaluation_service import FXRevaluationService
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get, scoped_queryset

logger = logging.getLogger(__name__)


class FXRevaluationViewSet(viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    @property
    def _service(self):
        return FXRevaluationService()

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        qs = RevaluationRun.objects.order_by('-created_at')
        if request.query_params.get('company'):
            qs = qs.filter(company_id=request.query_params['company'])
        return Response({'results': RevaluationRunSerializer(qs, many=True).data})

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            return Response(RevaluationRunSerializer(
                scoped_queryset(request, RevaluationRun, RevaluationRun.objects.prefetch_related('lines')).get(pk=pk)).data)
        except RevaluationRun.DoesNotExist:
            return Response({'error': 'Run not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create-run')
    def create_run(self, request):
        try:
            company = scoped_get(request, CompanyModelSnapShot, pk=request.data['company'])
            run = self._service.create_run(company, request.data.copy(), get_acting_employee(request))
            return Response(RevaluationRunSerializer(run).data, status=STATUS.HTTP_201_CREATED)
        except CompanyModelSnapShot.DoesNotExist:
            return Response({'error': 'Company not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=True, methods=['POST'], url_path='add-line')
    def add_line(self, request, pk=None):
        try:
            run = scoped_get(request, RevaluationRun, pk=pk)
            self._service.add_line(run, request.data.copy(), get_acting_employee(request))
            return Response(RevaluationRunSerializer(scoped_get(request, RevaluationRun, pk=pk)).data)
        except RevaluationRun.DoesNotExist:
            return Response({'error': 'Run not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('accounting-configuration', 'post')
    @action(detail=True, methods=['POST'], url_path='post-run')
    def post_run(self, request, pk=None):
        try:
            run = scoped_get(request, RevaluationRun, pk=pk)
            self._service.post_run(run, get_acting_employee(request))
            return Response(RevaluationRunSerializer(scoped_get(request, RevaluationRun, pk=pk)).data)
        except RevaluationRun.DoesNotExist:
            return Response({'error': 'Run not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
