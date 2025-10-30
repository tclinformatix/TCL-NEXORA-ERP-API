from ..configuration.utility_funcs.currency_funcs import CurrencyUtils
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
import logging

logger=logging.getLogger(__name__)
class AccountingUtilityViewset(viewsets.ViewSet):
    
    @property
    def currency_utils(self):
        return CurrencyUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='utils',permission_classes=[IsAuthenticated])
    def get_utility_informations(self,request):
        try:
            informations=self.currency_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            logger.error(f"Error fetching utility informations: {str(e)}",exc_info=True)
            return Response({'error':"Error while fetching utility informations!"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
 