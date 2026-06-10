import logging

from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db.models import ProtectedError

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

from accounting.tax_management.models import TaxCode
from accounting.tax_management.serializers import TaxCodeSerializer

logger = logging.getLogger(__name__)


class TaxCodeViewSet(viewsets.ViewSet):
    """CRUD for the company TaxCode master (VAT input / AIT withholding rates + GL routing)."""

    @property
    def _company(self):
        # Honors ?company_uuid= (or company / company_id) for multi-company
        # access; falls back to the user's own company.
        return UserAccessServiceUtils(self.request).get_scoped_company()

    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            qs = TaxCode.objects.filter(company=self._company).select_related('gl_account')
            if request.query_params.get('tax_type'):
                qs = qs.filter(tax_type=request.query_params['tax_type'])
            if request.query_params.get('is_active') is not None:
                qs = qs.filter(is_active=request.query_params['is_active'].lower() == 'true')
            return Response({'data': TaxCodeSerializer(qs, many=True).data})
        except Exception as e:
            logger.error('tax code fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_code(self, request):
        try:
            serializer = TaxCodeSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=self._company)
            return Response({'message': f'Tax code {obj.code} created.',
                             'data': TaxCodeSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('tax code create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_code(self, request, pk=None):
        try:
            obj = TaxCode.objects.get(pk=pk, company=self._company)
        except TaxCode.DoesNotExist:
            return Response({'error': 'Tax code not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            serializer = TaxCodeSerializer(obj, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save()
            return Response({'message': f'Tax code {obj.code} updated.',
                             'data': TaxCodeSerializer(obj).data})
        except Exception as e:
            logger.error('tax code update failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_code(self, request, pk=None):
        try:
            obj = TaxCode.objects.get(pk=pk, company=self._company)
        except TaxCode.DoesNotExist:
            return Response({'error': 'Tax code not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            obj.delete()
            return Response({'message': 'Tax code deleted.'})
        except ProtectedError:
            return Response({'error': 'Tax code is in use and cannot be deleted; deactivate it instead.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)
