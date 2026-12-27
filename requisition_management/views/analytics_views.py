from rest_framework import viewsets
from rest_framework import status as STATUS
from rest_framework.decorators import action
from rest_framework.response import Response

from authentication.permissions import IsAuthenticated
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
from requisition_management.utils.requisition_utils import BudgetUtils
from requisition_management.utils.analytics_utils import RequisitionAnalyticsUtils

import logging

logger = logging.getLogger(__name__)


class RequisitionAnalyticsViewSet(viewsets.ViewSet):
    """ViewSet for Requisition Analytics"""
    
    @property
    def analytics_utils(self):
        return RequisitionAnalyticsUtils(self.request)

    def _get_common_params(self, request):
        """Extract common query parameters for analytics"""
        return {
            'date_from': request.query_params.get('date_from'),
            'date_to': request.query_params.get('date_to'),
            'project': request.query_params.get('project'),
            'projects': request.query_params.get('projects'),
            'group_by': request.query_params.get('group_by', 'monthly'),
        }

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='dashboard', permission_classes=[IsAuthenticated])
    def get_dashboard(self, request):
        """
        Get comprehensive dashboard summary.
        
        Query Parameters:
            - date_from: Start date (YYYY-MM-DD)
            - date_to: End date (YYYY-MM-DD)
            - project: Single project code
            - projects: Multiple project codes (comma-separated)
            - group_by: Grouping for trends (daily, weekly, monthly)
        """
        try:
            params = self._get_common_params(request)
            data = self.analytics_utils.get_dashboard_summary(params)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching dashboard: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching dashboard. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='by-project', permission_classes=[IsAuthenticated])
    def get_project_analytics(self, request):
        """
        Get requisition analytics by project.
        Chart-ready data for bar charts.
        """
        try:
            params = self._get_common_params(request)
            data = self.analytics_utils.get_project_analytics(params)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching project analytics: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project analytics. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='by-category', permission_classes=[IsAuthenticated])
    def get_category_analytics(self, request):
        """
        Get analytics by item category.
        Chart-ready data for pie/treemap charts.
        """
        try:
            params = self._get_common_params(request)
            data = self.analytics_utils.get_category_analytics(params)
            return Response(data, status=STATUS.HTTP_200_OK)
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching category analytics: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching category analytics. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @require_hrm_permission('requisition-list', 'view')
    @action(detail=False, methods=['GET'], url_path='project-budget/(?P<project_code>[^/.]+)', permission_classes=[IsAuthenticated])
    def get_project_budget_overview(self, request, project_code=None):
        """
        Get budget overview for a specific project.
        """
        try:
            # The project must be one the caller's company owns. Without this
            # the code came straight off the URL into
            # `Project.objects.get(project_code=...)` with no scoping of any
            # kind, so anyone holding `requisition:view` could read any
            # project's planned cost, consumption and variance by guessing a
            # code -- and project codes are short and sequential.
            #
            # Checked here rather than inside `BudgetUtils`, which is a
            # request-free helper shared with the project module and has no
            # caller to scope against.
            if not self.analytics_utils.owns_project(project_code):
                return Response(
                    {'error': 'You do not have access to this project.'},
                    status=STATUS.HTTP_403_FORBIDDEN
                )

            data = BudgetUtils.get_project_budget_overview(project_code)
            if data:
                return Response(data, status=STATUS.HTTP_200_OK)
            return Response(
                {'error': f"No budget data found for project: {project_code}"},
                status=STATUS.HTTP_404_NOT_FOUND
            )
            
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching project budget overview: {message}", exc_info=True)
            return Response(
                {'error': f"Error fetching project budget overview. {message}"},
                status=STATUS.HTTP_500_INTERNAL_SERVER_ERROR
            )