import logging

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets, status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from inventory_management.stock_transfer.models import StockTransferLineItem
from requisition_management.pagination import CustomPageNumberPagination

from audit.utils import get_object_audit_history, get_model_class_history, build_identifier_fields
from system_manager.error_flattener import flatten_error

from inventory_management.material_issue.models import MaterialIssue,MaterialIssueLineItem
from inventory_management.material_issue.utils.material_issue_utils import MaterialIssueUtils
from inventory_management.material_issue.serializers.material_issue_serializers import (
    MaterialIssueListSerializer, MaterialIssueDetailSerializer,
)
from permission_manager.decorators import require_hrm_permission

logger = logging.getLogger(__name__)


class MaterialIssueViewSet(viewsets.ViewSet):
    """
    ViewSet for Material Issue (warehouse consumption to project / cost center).

    Endpoints:
        GET    /utils/                         – utility info (statuses, warehouses, projects, cost centers)
        GET    /fetch/                         – list material issues (filterable)
        GET    /{id}/detail/                   – full detail
        POST   /create/                        – create DRAFT (free-form)
        POST   /create-from-requisition/       – seed DRAFT from an APPROVED requisition
        GET    /issuable-grn-lines/?grn=       – remaining-issuable lines of a GRN
        POST   /create-from-grn/               – seed DRAFT from selected GRN lines
        GET    /lookups/{...}/                 – module-owned, paginated picker sources
        PATCH  /{id}/update/                   – update DRAFT header
        DELETE /{id}/delete/                   – delete DRAFT
        POST   /{id}/lines/add/                – add line to DRAFT
        PATCH  /{id}/lines/{line_id}/update/   – update line
        DELETE /{id}/lines/{line_id}/delete/   – remove line
        POST   /{id}/submit-approval/          – DRAFT → PENDING_APPROVAL (signatory)
        POST   /{id}/reject/                   – reject (DRAFT | PENDING_APPROVAL)
        POST   /{id}/reverse/                  – reverse an APPROVED issue
    """

    pagination_class = CustomPageNumberPagination

    @property
    def utils(self):
        return MaterialIssueUtils(self.request)

    @property
    def paginator(self):
        if not hasattr(self, '_paginator'):
            self._paginator = self.pagination_class()
        return self._paginator

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='utils', permission_classes=[IsAuthenticated])
    def utility_information(self, request):
        try:
            return Response(self.utils._utility_information(), status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            logger.error('Material Issue utils failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='fetch', permission_classes=[IsAuthenticated])
    def fetch(self, request):
        try:
            params = {k: v for k, v in {
                'company_id': request.query_params.get('company_id'),
                'status': request.query_params.get('status'),
                'warehouse': request.query_params.get('warehouse'),
                'project': request.query_params.get('project'),
                'requisition': request.query_params.get('requisition'),
                'cost_center': request.query_params.get('cost_center'),
                'purchase_order': request.query_params.get('purchase_order'),
                'source_grn': request.query_params.get('source_grn'),
                'grn': request.query_params.get('grn'),
                'item': request.query_params.get('item'),
                'source_link_basis': request.query_params.get('source_link_basis'),
                'date_from': request.query_params.get('date_from'),
                'date_to': request.query_params.get('date_to'),
                'is_reversed': request.query_params.get('is_reversed'),
                'search': request.query_params.get('search'),
            }.items() if v is not None}
            if 'is_reversed' in params:
                params['is_reversed'] = params['is_reversed'].lower() == 'true'

            queryset = self.utils.fetch_issues(params)
            page = self.paginator.paginate_queryset(queryset, request)
            if page is not None:
                return self.paginator.get_paginated_response(
                    MaterialIssueListSerializer(page, many=True).data)
            return Response({'results': MaterialIssueListSerializer(queryset, many=True).data},
                            status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch material issues failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('material-issue', 'view')
    @action(detail=True, methods=['GET'], url_path='fetch-lines', permission_classes=[IsAuthenticated])
    def fetch_lines(self, request,pk=None):
        try:
            return Response(self.utils.fetch_line_item(pk),status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('fetch material issue lines failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('material-issue', 'view')
    @action(detail=True, methods=['GET'], url_path='detail', permission_classes=[IsAuthenticated])
    def get_detail(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return Response({'data': MaterialIssueDetailSerializer(issue,context={'request':request}).data})

    @require_hrm_permission('material-issue', 'create')
    @action(detail=False, methods=['POST'], url_path='create', permission_classes=[IsAuthenticated])
    def create_issue(self, request):
        return self.utils.create_issue(request.data)

    @require_hrm_permission('material-issue', 'create')
    @action(detail=False, methods=['POST'], url_path='create-from-requisition', permission_classes=[IsAuthenticated])
    def create_from_requisition(self, request):
        return self.utils.create_from_requisition(request.data)

    @require_hrm_permission('material-issue', 'view')
    @action(detail=False, methods=['GET'], url_path='issuable-grn-lines',
            permission_classes=[IsAuthenticated])
    def issuable_grn_lines(self, request):
        """Remaining-issuable lines of a GRN, for the create-from-GRN picker."""
        return self.utils.fetch_issuable_grn_lines(request.query_params)

    @require_hrm_permission('material-issue', 'create')
    @action(detail=False, methods=['POST'], url_path='create-from-grn',
            permission_classes=[IsAuthenticated])
    def create_from_grn(self, request):
        return self.utils.create_from_grn(request.data)

    @require_hrm_permission('material-issue', 'update')
    @action(detail=True, methods=['PATCH'], url_path='update', permission_classes=[IsAuthenticated])
    def update_issue(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_issue(issue, request.data)

    @require_hrm_permission('material-issue', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete', permission_classes=[IsAuthenticated])
    def delete_issue(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_issue(issue)

    @require_hrm_permission('material-issue', 'update')
    @action(detail=True, methods=['POST'], url_path='lines/add', permission_classes=[IsAuthenticated])
    def add_line(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.add_line_item(issue, request.data)

    @require_hrm_permission('material-issue', 'update')
    @action(detail=True, methods=['PATCH'], url_path=r'lines/(?P<line_id>[^/.]+)/update', permission_classes=[IsAuthenticated])
    def update_line(self, request, pk=None, line_id=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(issue, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.update_line_item(issue, line, request.data)

    @require_hrm_permission('material-issue', 'update')
    @action(detail=True, methods=['DELETE'], url_path=r'lines/(?P<line_id>[^/.]+)/delete', permission_classes=[IsAuthenticated])
    def delete_line(self, request, pk=None, line_id=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        line, error = self.utils.get_line(issue, line_id)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.delete_line_item(issue, line)

    @require_hrm_permission('material-issue', 'submit')
    @action(detail=True, methods=['POST'], url_path='submit-approval', permission_classes=[IsAuthenticated])
    def submit_approval(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.submit_for_approval(issue)

    @require_hrm_permission('material-issue', 'protected')
    @action(detail=True, methods=['POST'], url_path='reject', permission_classes=[IsAuthenticated])
    def reject(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reject(issue, request.data)

    @require_hrm_permission('material-issue', 'reverse')
    @action(detail=True, methods=['POST'], url_path='reverse', permission_classes=[IsAuthenticated])
    def reverse(self, request, pk=None):
        issue, error = self.utils.get_issue(pk)
        if error:
            return Response({'error': error}, status=STATUS.HTTP_404_NOT_FOUND)
        return self.utils.reverse(issue, request.data)

    @require_hrm_permission('material-issue', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-history', permission_classes=[IsAuthenticated])
    def get_history(self, request, pk=None):
        try:
            issue = MaterialIssue.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=issue,
                identifier_fields=build_identifier_fields(issue),
                label='Material Issue',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except MaterialIssue.DoesNotExist:
            return Response({'error': f'Material Issue not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Material Issue history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('material-issue', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-model-history', permission_classes=[IsAuthenticated])
    def get_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=MaterialIssue,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Material Issue model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('material-issue', 'audit-view')
    @action(detail=True, methods=['GET'], url_path='get-line-history', permission_classes=[IsAuthenticated])
    def get_line_history(self, request, pk=None):
        try:
            material_issue_line_item = MaterialIssueLineItem.objects.get(pk=pk)
            history = get_object_audit_history(
                obj=material_issue_line_item,
                identifier_fields=build_identifier_fields(material_issue_line_item),
                label='Material Issue Line Item',
            )
            return Response(history, status=STATUS.HTTP_200_OK)
        except MaterialIssueLineItem.DoesNotExist:
            return Response({'error': f'Material Issue Line Item not found with ID: {pk}'},
                            status=STATUS.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error('Material Issue Line Item history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('material-issue', 'audit-view-model')
    @action(detail=False, methods=['GET'], url_path='get-line-model-history', permission_classes=[IsAuthenticated])
    def get_line_model_history(self, request):
        try:
            return Response(get_model_class_history(model_class=MaterialIssueLineItem,request=request), status=STATUS.HTTP_200_OK)
        except Exception as e:
            logger.error('Material Issue Line Item model history failed: %s', e, exc_info=True)
            return Response({'error': flatten_error(e)}, status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
