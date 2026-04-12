from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from ..utils.asset_category_utils import AssetCategoryUtils
import logging

logger=logging.getLogger(__name__)
class AssetManagementUtilityViewset(viewsets.ViewSet):

    @property
    def asset_category_utils(self):
        return AssetCategoryUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='category/utils',permission_classes=[IsAuthenticated])
    def get_asset_category_utility_informations(self,request):
        try:
            informations=self.asset_category_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching asset category utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching asset category utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 