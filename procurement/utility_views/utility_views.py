from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from system_manager.error_flattener import flatten_error
from ..purchase_order.utils.requisition_raised_for_po_utils import RequisitionRaisedForPOUtils
from ..purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
import logging

logger=logging.getLogger(__name__)
class ProcurementManagementUtilityViewset(viewsets.ViewSet):

    @property
    def requisition_reaise_for_po_utils(self):
        return RequisitionRaisedForPOUtils(self.request)
    
    @property
    def po_utils(self):
        return PurchaseOrderUtils(self.request)
    
    @action(detail=False,methods=['GET'],url_path='requisition-raised-for-po/utils',permission_classes=[IsAuthenticated])
    def get_requisition_raised_for_po_utility_informations(self,request):
        try:
            informations=self.requisition_reaise_for_po_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching requisition raised for po utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching requisition raised for po utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @action(detail=False,methods=['GET'],url_path='po/utils',permission_classes=[IsAuthenticated])
    def get_po_utility_informations(self,request):
        try:
            informations=self.po_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching po utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching po utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)