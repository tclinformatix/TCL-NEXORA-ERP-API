from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
import logging
from ..project_type.utils import ProjectTypeUtils

logger=logging.getLogger(__name__)
class ProjectManagementUtilityViewset(viewsets.ViewSet):

    @property
    def project_type_utils(self):
        return ProjectTypeUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='project-type/utils',permission_classes=[IsAuthenticated])
    def get_project_type_utility_informations(self,request):
        try:
            informations=self.project_type_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching project type utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching project type utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    