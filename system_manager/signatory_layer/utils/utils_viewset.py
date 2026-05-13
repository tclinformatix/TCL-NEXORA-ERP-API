from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from ..erp_signatory_engine.utils import ERPSignatoryEngineUtils
from ..erp_signatory_layer.utils import ERPSignatoryLayerUtils
from .utils import ERPSignatoryUtils
import logging

logger=logging.getLogger(__name__)
class ERPSignatoryUtilityViewset(viewsets.ViewSet):
    
    @property
    def erp_signatory_engine_utils(self):
        return ERPSignatoryEngineUtils(self.request)

    @property
    def erp_signatory_layer_utils(self):
        return ERPSignatoryLayerUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='engine',permission_classes=[IsAuthenticated])
    def get_erp_signatory_engine_utils(self,request):
        try:
            data = self.erp_signatory_engine_utils.utils()
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching erp signatory engine utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching erp signatory engine utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 

    @action(detail=False,methods=['GET'],url_path='signatory-layer',permission_classes=[IsAuthenticated])
    def get_erp_signatory_layer_utils(self,request):
        try:
            data = self.erp_signatory_layer_utils.utils()
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching erp signatory layer utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching erp signatory layer utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @action(detail=False,methods=['GET'],url_path='content-list',permission_classes=[IsAuthenticated])
    def get_content_list(self,request):
        try:
            erp_signatory_util = ERPSignatoryUtils(request)
            data = erp_signatory_util.get_content_list()
            return Response(data,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching content type lists from utility informations: {str(e)}",exc_info=True)
            return Response({'error':f"Error while fetching content type lists from utility informations: {str(e)}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    

 