import logging

from django.http import HttpResponse
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import ProtectedError

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.cheque_management.models import ChequePrintTemplate
from accounting.cheque_management.serializers.cheque_serializers import ChequePrintTemplateSerializer
from accounting.cheque_management.utils.cheque_print_service import ChequePrintService

logger = logging.getLogger(__name__)


class ChequePrintTemplateViewSet(viewsets.ViewSet):
    """CRUD for per-bank cheque print templates + a calibration test print."""

    permission_classes = [IsAuthenticated]

    @property
    def _company(self):
        return UserAccessServiceUtils(self.request).get_scoped_company()

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            qs = ChequePrintTemplate.objects.filter(company=self._company).select_related('bank')
            if request.query_params.get('bank'):
                qs = qs.filter(bank_id=request.query_params['bank'])
            if request.query_params.get('is_active') is not None:
                qs = qs.filter(is_active=request.query_params['is_active'].lower() == 'true')
            return Response({'data': ChequePrintTemplateSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('cheque print template fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self._company)
            return Response({'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_template(self, request):
        try:
            serializer = ChequePrintTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=self._company)
            return Response({'message': f'Template "{obj.name}" created.',
                             'data': ChequePrintTemplateSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('cheque print template create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_template(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self._company)
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            serializer = ChequePrintTemplateSerializer(obj, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response({'message': 'Template updated.',
                             'data': ChequePrintTemplateSerializer(obj).data})
        except Exception as e:
            logger.error('cheque print template update failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_template(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self._company)
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            obj.delete()
            return Response({'message': 'Template deleted.'})
        except ProtectedError:
            return Response({'error': 'Template is in use and cannot be deleted; deactivate it instead.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['POST'], url_path='set-default')
    def set_default(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self._company)
            obj.is_default = True
            obj.save()  # model.save() unsets siblings within the same (company, bank) scope
            return Response({'message': 'Template set as default.',
                             'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['GET'], url_path='test-print')
    def test_print(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self._company)
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            pdf = ChequePrintService().test_print(obj)
            resp = HttpResponse(pdf, content_type='application/pdf')
            resp['Content-Disposition'] = f'inline; filename="cheque-calibration-{obj.name}.pdf"'
            return resp
        except Exception as e:
            logger.error('cheque test print failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)
