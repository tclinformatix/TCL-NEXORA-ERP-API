import logging

from django.http import HttpResponse
from django.db import DatabaseError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from django.db.models import ProtectedError

from authentication.permissions import IsAuthenticated
from system_manager.error_flattener import flatten_error
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.company_scope import company_accessible, scoped_get
from audit.utils import get_model_class_history
from audit.mixins import AuditLogMixin

from accounting.cheque_management.models import ChequePrintTemplate
from accounting.cheque_management.serializers.cheque_serializers import ChequePrintTemplateSerializer
from accounting.cheque_management.utils.cheque_print_service import ChequePrintService
from accounting.cheque_management.utils.history_service import ChequeHistoryService
from snapshot.serializers import CompanyModelSnapshotListSerializer
from django.db.models import Q
from requisition_management.pagination import CustomPageNumberPagination
from ..models import Bank
from permission_manager.decorators import require_hrm_permission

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
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)
    
    @require_hrm_permission('print-templates', 'view')
    @action(detail=False,methods=['GET'],url_name='utils')
    def utils(self,request):
        try:
            builder = MetadataBuilder(request)
            if builder.wants('static'):
                builder.add_companies(self.user_companies)
            if builder.wants('banks'):
                builder.add_list('banks', Bank.objects.filter(company__id=builder.require_accessible_company()).order_by('name'),
                                 ['id', 'name'], ['name'])
            return Response(builder.build(), status=STATUS.HTTP_200_OK)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_403_FORBIDDEN)
        except Exception as e:
            return Response({'error':flatten_error(e)},status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('print-templates', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch')
    def fetch(self, request):
        try:
            company_id = request.query_params.get('company_id')
            if not company_id:
                return Response({'error':'Company ID is required'},status=STATUS.HTTP_400_BAD_REQUEST)
            if not company_accessible(request, company_id):
                return Response({'error': 'You do not have access to this company.'},
                                status=STATUS.HTTP_403_FORBIDDEN)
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

    @require_hrm_permission('print-templates', 'view')
    @action(detail=True, methods=['GET'], url_path='get')
    def get_one(self, request, pk=None):
        try:
            obj = scoped_get(request, ChequePrintTemplate, pk=pk)
            return Response({'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('print-templates', 'create')
    @action(detail=False, methods=['POST'], url_path='create')
    def create_template(self, request):
        try:
            serializer = ChequePrintTemplateSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            obj = serializer.save(company=self.user_access_service_utils.get_scoped_company())
            AuditLogMixin().log_action(
                request=request,
                action='CREATE',
                instance=obj,
                changes={'name': obj.name, 'bank': str(obj.bank_id) if obj.bank_id else None},
            )
            return Response({'message': f'Template "{obj.name}" created.',
                             'data': ChequePrintTemplateSerializer(obj).data}, status=STATUS.HTTP_201_CREATED)
        except Exception as e:
            logger.error('cheque print template create failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('print-templates', 'update')
    @action(detail=True, methods=['PUT', 'PATCH'], url_path='update')
    def update_template(self, request, pk=None):
        try:
            obj = scoped_get(request, ChequePrintTemplate, pk=pk)
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            old_data = {f: str(getattr(obj, f, '')) for f in request.data.keys() if hasattr(obj, f)}
            serializer = ChequePrintTemplateSerializer(obj, data=request.data, partial=True)
            serializer.is_valid(raise_exception=True)
            serializer.save(company=obj.company)
            if old_data:
                AuditLogMixin().log_action(
                    request=request,
                    action='UPDATE',
                    instance=obj,
                    changes={'before': old_data},
                )
            return Response({'message': 'Template updated.',
                             'data': ChequePrintTemplateSerializer(obj).data})
        except Exception as e:
            logger.error('cheque print template update failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('print-templates', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete')
    def delete_template(self, request, pk=None):
        try:
            obj = scoped_get(request, ChequePrintTemplate, pk=pk)
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)
        try:
            AuditLogMixin().log_action(
                request=request,
                action='DELETE',
                instance=obj,
                changes={'deleted': {'name': obj.name, 'bank': str(obj.bank_id) if obj.bank_id else None}},
            )
            obj.delete()
            return Response({'message': 'Template deleted.'})
        except ProtectedError:
            return Response({'error': 'Template is in use and cannot be deleted; deactivate it instead.'},
                            status=STATUS.HTTP_400_BAD_REQUEST)

    @require_hrm_permission('print-templates', 'create')
    @action(detail=True, methods=['POST'], url_path='set-default')
    def set_default(self, request, pk=None):
        try:
            obj = scoped_get(request, ChequePrintTemplate, pk=pk)
            obj.is_default = True
            obj.save()  # model.save() unsets siblings within the same (company, bank) scope
            AuditLogMixin().log_action(
                request=request,
                action='UPDATE',
                instance=obj,
                changes={'is_default': {'old': False, 'new': True}},
            )
            return Response({'message': 'Template set as default.',
                             'data': ChequePrintTemplateSerializer(obj).data})
        except ChequePrintTemplate.DoesNotExist:
            return Response({'error': 'Template not found.'}, status=STATUS.HTTP_404_NOT_FOUND)

    @require_hrm_permission('print-templates', 'view')
    @action(detail=True, methods=['GET'], url_path='test-print')
    def test_print(self, request, pk=None):
        try:
            obj = scoped_get(request, ChequePrintTemplate, pk=pk)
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

    # ── history ──────────────────────────────────────────────────────────────
    @require_hrm_permission('print-templates', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-cheque-print-template-history')
    def get_history(self, request, pk=None):
        """Return CRUDLog audit history for a Cheque Print Template."""
        try:
            history = ChequeHistoryService().get_cheque_print_template_history(pk, self.user_companies)
            return Response(history, status=STATUS.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get_history (ChequePrintTemplate): {message}", exc_info=True)
            return Response(
                {'error': f'An unexpected error occurred while fetching Cheque Print Template history. {message}'},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('print-templates', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-cheque-print-template-model-history')
    def get_model_history(self, request):
        try:
            model_history = get_model_class_history(model_class=ChequePrintTemplate,request=request)
            return Response(model_history, status=STATUS.HTTP_200_OK)
        except DatabaseError as e:
            message = flatten_error(e)
            logger.error(f"Database error in get Cheque Print Template model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching Cheque Print Template model history.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in get Cheque Print Template model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )
