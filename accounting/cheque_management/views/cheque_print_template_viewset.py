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
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from requisition_management.pagination import CustomPageNumberPagination
from ..models import Bank

logger = logging.getLogger(__name__)


class ChequePrintTemplateViewSet(viewsets.ViewSet):
    """CRUD for per-bank cheque print templates + a calibration test print."""
    pagination_class = CustomPageNumberPagination
    permission_classes = [IsAuthenticated]

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator
    
    @property
    def user_companies(self):
        return self.user_access_service_utils.get_user_company()[1]
    
    @property
    def user_company(self):
        return self.user_access_service_utils.get_user_company()[0]
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_name='utils')
    def utils(self,request):
        try:
            information = {}
            company_id = request.query_params.get('company_id')
            information['companies'] = CompanyModelSnapshotListSerializer(self.user_companies,many=True).data
            if company_id:
                information['banks'] = list(Bank.objects.filter(company__id=company_id).values('id','name'))

            return Response(information,status=STATUS.HTTP_200_OK)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            qs = ChequePrintTemplate.objects.filter(company__id=company_id).select_related('bank')
            if request.query_params.get('bank'):
                qs = qs.filter(bank_id=request.query_params['bank'])
            if request.query_params.get('is_active') is not None:
                qs = qs.filter(is_active=request.query_params['is_active'].lower() == 'true')
            search = request.query_params.get('search')
            if search:
                qs = qs.filter(Q(name__icontains=search))
            page = self.paginator.paginate_queryset(qs, request)
            return self.paginator.get_paginated_response(ChequePrintTemplateSerializer(page, many=True).data)
        except Exception as e:
            logger.error('cheque print template fetch failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self.user_company)
            return Response({'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=False, methods=['POST'], url_path='create')
    def create_template(self, request):
        try:
            serializer = ChequePrintTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=self.user_company)
            return Response({'message': f'Template "{obj.name}" created.',
                             'data': ChequePrintTemplateSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('cheque print template create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_template(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self.user_company)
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
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self.user_company)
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
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self.user_company)
            obj.is_default = True
            obj.save()  # model.save() unsets siblings within the same (company, bank) scope
            return Response({'message': 'Template set as default.',
                             'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=['GET'], url_path='test-print')
    def test_print(self, request, pk=None):
        try:
            obj = ChequePrintTemplate.objects.get(pk=pk, company=self.user_company)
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
