from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
import logging
from ..project_type.utils import ProjectTypeUtils
from ..project.utils import ProjectUtils
from ..boq_management.boq_header.utils import BOQHeaderUtils
from ..boq_management.boq_header_lineitem.utils import BOQHeaderLineItemsUtils
from ..budgeting_and_estimation.boq_budgeting_header.utils import BOQBudgetingHeaderUtils
from ..budgeting_and_estimation.boq_budgeting_line.utils import BOQBudgetingLineUtils

logger=logging.getLogger(__name__)
class ProjectManagementUtilityViewset(viewsets.ViewSet):

    @property
    def project_type_utils(self):
        return ProjectTypeUtils(self.request)
    
    @property
    def project_utils(self):
        return ProjectUtils(self.request)

    @property
    def boq_header_utils(self):
        return BOQHeaderUtils(self.request)
    
    @property
    def boq_header_line_items_utils(self):
        return BOQHeaderLineItemsUtils(self.request)

    @property
    def boq_budgeting_header_utils(self):
        return BOQBudgetingHeaderUtils(self.request)
    
    @property
    def boq_budgeting_line_utils(self):
        return BOQBudgetingLineUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='project-type/utils',permission_classes=[IsAuthenticated])
    def get_project_type_utility_informations(self,request):
        try:
            informations=self.project_type_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching project type utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching project type utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
    
    @action(detail=False,methods=['GET'],url_path='project/utils',permission_classes=[IsAuthenticated])
    def get_project_utility_informations(self,request):
        try:
            informations=self.project_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching project utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching project utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
    
    @action(detail=False,methods=['GET'],url_path='boq-header/utils',permission_classes=[IsAuthenticated])
    def get_boq_header_utility_informations(self,request):
        try:
            informations=self.boq_header_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching boq header utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching boq header utlity informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-header-line-items/utils',permission_classes=[IsAuthenticated])
    def get_boq_header_line_items_informations(self,request):
        try:
            informations=self.boq_header_line_items_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching boq header line item utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching boq header line item utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-budgeting-header/utils',permission_classes=[IsAuthenticated])
    def get_boq_budgeting_header_utility_informations(self,request):
        try:
            informations=self.boq_budgeting_header_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching boq budgeting header utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching boq budgeting header utlity informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @action(detail=False,methods=['GET'],url_path='boq-budgeting-line/utils',permission_classes=[IsAuthenticated])
    def get_boq_budgeting_line_utility_informations(self,request):
        try:
            informations=self.boq_budgeting_line_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching boq budgeting line utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching boq budgeting line utlity informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    