import logging
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from ..utils.requisition_utils import RequisitionUtils
from ..utils.line_item_utils import LineItemUtils
from ..utils.analytics_utils import RequisitionAnalyticsUtils

logger=logging.getLogger(__name__)

class RequisitionManagementUtilityViewset(viewsets.ViewSet):
    @property
    def requisition_utils(self):
        return RequisitionUtils(self.request)
    
    @property
    def requisition_line_item_utils(self):
        return LineItemUtils(self.request)
    
    @property
    def requisition_analytics_utils(self):
        return RequisitionAnalyticsUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='informations/utils',permission_classes=[IsAuthenticated])
    def get_requisition_informations(self,request):
        try:
            informations=self.requisition_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching requisition management utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while requisition management utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @action(detail=False, methods=['GET'], url_path='cost-centers', permission_classes=[IsAuthenticated])
    def fetch_cost_centers(self, request):
        """
        Fetch cost centers for dropdown use.

        Query Parameters:
            - project: Filter by project UUID (optional)
        """
        try:
            from cost_center.models import CostCenter

            project_id = request.query_params.get('project')
            queryset = CostCenter.objects.order_by('cost_center_name')
            if project_id:
                queryset = queryset.filter(cost_center_project__id=project_id)

            data = [
                {
                    'id': str(cc.id),
                    'cost_center_name': cc.cost_center_name,
                    'short_name': cc.short_name,
                }
                for cc in queryset
            ]
            return Response(data, status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching cost centers: {str(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching cost centers. {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

    @action(detail=False, methods=['GET'], url_path='project-works', permission_classes=[IsAuthenticated])
    def fetch_project_works(self, request):
        """
        Fetch project works for a given project, scoped to the current user's company.

        Query Parameters:
            - project: Project code (required)
        """
        try:
            project_code = request.query_params.get('project')
            if not project_code:
                return Response(
                    {'error': "'project' query parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            company = self.requisition_utils._get_user_company()

            from project_management.models import ProjectWorks

            queryset = ProjectWorks.objects.filter(
                project__project_type__company=company,
                project__project_code=project_code,
            ).order_by('project_work_name').values(
                'project_work_id', 'project_work_name', 'project_work_status'
            )

            return Response(list(queryset), status=status.HTTP_200_OK)

        except Exception as e:
            logger.error(f'Error fetching project works: {str(e)}', exc_info=True)
            return Response(
                {'error': f'Error fetching project works. {str(e)}'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )