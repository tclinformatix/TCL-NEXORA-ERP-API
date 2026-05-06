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