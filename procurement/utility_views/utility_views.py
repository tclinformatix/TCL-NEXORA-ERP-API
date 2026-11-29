from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from permission_manager.decorators import require_any_permission, require_hrm_permission
from system_manager.error_flattener import flatten_error
from ..purchase_order.utils.requisition_raised_for_po_utils import RequisitionRaisedForPOUtils
from ..purchase_order.utils.purchase_order_utils import PurchaseOrderUtils
from ..purchase_order.utils.po_analytics_utils import PurchaseOrderAnalyticsUtils
from ..terms_and_conditions.utils import TermsandConditionsUtils
from ..rfq.utils.rfq_utils import RFQUtils
from ..rfq.utils.supplier_quotation_utils import SupplierQuotationUtils
from ..rfq.utils.quotation_comparison_utils import QuotationComparisonUtils
from ..rfq.utils.supplier_quotation_line_item_utils import SupplierQuotationLineItemUtils
import logging

logger=logging.getLogger(__name__)

# Dropdown/lookup data, gated by the pages that load it.
RAISE_PAGES = [('raised-requisitions-for-purchase', 'view'), ('raised-requisitions-for-purchase', 'create'), ('requisition-list', 'view'), ('approved-requisitions', 'view')]

# Purchase order list, create and edit.
PO_PAGES = [('purchase-order', 'view'), ('purchase-order', 'create'), ('purchase-order', 'update')]

# Terms are picked on the terms page and on a purchase order.
TERMS_PAGES = [('terms-and-conditions', 'view'), ('terms-and-conditions', 'create'), ('purchase-order', 'view'), ('purchase-order', 'create'), ('purchase-order', 'update')]

# Request for quotation.
RFQ_PAGES = [('request-for-quotation', 'view'), ('request-for-quotation', 'create'), ('request-for-quotation', 'update')]

# Supplier quotation.
QUOTATION_PAGES = [('supplier-quotation', 'view'), ('supplier-quotation', 'create'), ('supplier-quotation', 'update')]

# Comparative statement.
CS_PAGES = [('comparative-statement', 'view'), ('comparative-statement', 'create'), ('comparative-statement', 'update')]


class ProcurementManagementUtilityViewset(viewsets.ViewSet):

    @property
    def requisition_raised_for_po(self):
        return RequisitionRaisedForPOUtils(self.request)
    
    @property
    def po(self):
        return PurchaseOrderUtils(self.request)

    @property
    def po_analytics(self):
        return PurchaseOrderAnalyticsUtils(self.request)

    @require_hrm_permission('purchase-order', 'view')
    @action(detail=False, methods=['GET'], url_path='item/price-history',
            permission_classes=[IsAuthenticated])
    def get_item_price_history(self, request):
        """Committed purchase prices for one item, grouped by supplier, plus a trend series.

        Query params: item_id (required), exclude_po_id, limit (default 10).
        """
        try:
            item_id = request.query_params.get('item_id')
            if not item_id:
                return Response({'error': 'item_id is required.'}, status=status.HTTP_400_BAD_REQUEST)

            informations = self.po_analytics.item_price_history(
                item_id=item_id,
                exclude_po_id=request.query_params.get('exclude_po_id'),
                limit=request.query_params.get('limit', 10),
            )
            return Response(data=informations, status=status.HTTP_200_OK)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching item price history: {message}", exc_info=True)
            return Response(
                {'error': f"Error while fetching item price history: {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

    @property
    def terms_and_conditions(self):
        return TermsandConditionsUtils(self.request)
    
    @property
    def rfq(self):
        return RFQUtils(self.request)
    
    @property
    def supplier_quotation_line_items(self):
        return SupplierQuotationLineItemUtils(self.request)
    
    @property
    def supplier_quotation(self):
        return SupplierQuotationUtils(self.request)
    
    @property
    def comparision_cs(self):
        return QuotationComparisonUtils(self.request)
    
    @require_any_permission(RAISE_PAGES)
    @action(detail=False,methods=['GET'],url_path='requisition-raised-for-po/utils',permission_classes=[IsAuthenticated])
    def get_requisition_raised_for_po_utility_informations(self,request):
        try:
            informations=self.requisition_raised_for_po.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching requisition raised for po utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching requisition raised for po utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_any_permission(PO_PAGES)
    @action(detail=False,methods=['GET'],url_path='po/utils',permission_classes=[IsAuthenticated])
    def get_po_utility_informations(self,request):
        try:
            informations=self.po.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching po utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching po utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(PO_PAGES)
    @action(detail=False,methods=['GET'],url_path='po-requisition-list/utils',permission_classes=[IsAuthenticated])
    def get_po_requisition_list_utility_informations(self,request):
        try:
            company_id = self.request.query_params.get('company_id')
            requisition_no = self.request.query_params.get('search')
            # "From Raised PO" searches raises; ids from the requisition list would be wrong there.
            if self.request.query_params.get('po_creation_type') == 'from_raised_po':
                if not company_id:
                    return Response({'error': 'Company ID is required'}, status=status.HTTP_400_BAD_REQUEST)
                informations=self.po._get_requisition_raised_for_po(company_id,requisition_no)
            else:
                informations=self.po._get_requisitions(company_id,requisition_no)
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching po utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching po utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_any_permission(TERMS_PAGES)
    @action(detail=False,methods=['GET'],url_path='terms-and-conditions/utils',permission_classes=[IsAuthenticated])
    def get_terms_and_conditions_utility_informations(self,request):
        try:
            informations=self.terms_and_conditions.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching terms and conditions utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching terms and conditions utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(RFQ_PAGES)
    @action(detail=False,methods=['GET'],url_path='rfq/utils',permission_classes=[IsAuthenticated])
    def get_rfq_utility_informations(self,request):
        try:
            informations=self.rfq.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching rfq utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching rfq utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(RFQ_PAGES)
    @action(detail=False,methods=['GET'],url_path='rfq/capable-vendors',permission_classes=[IsAuthenticated])
    def get_rfq_capable_vendors(self,request):
        """Vendors ranked by how much of this RFQ's items they can deliver.

        ?company_id=<uuid> plus one of raised_for_po_id | po_id | rfq_id.
        Matching is done against VendorCapability on three tiers (exact item /
        sub-category / category) — see supplier_management.VendorMatchUtils.
        """
        try:
            informations=self.rfq.capable_vendors(
                company_id=request.query_params.get('company_id'),
                raised_for_po_id=request.query_params.get('raised_for_po_id'),
                po_id=request.query_params.get('po_id'),
                rfq_id=request.query_params.get('rfq_id'),
            )
            return Response(data=informations,status=status.HTTP_200_OK)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching rfq capable vendors: {message}",exc_info=True)
            return Response({'error':f"Error while fetching rfq capable vendors: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_any_permission(QUOTATION_PAGES)
    @action(detail=False,methods=['GET'],url_path='supplier-quotation-line-item/utils',permission_classes=[IsAuthenticated])
    def get_supplier_quotation_line_item_utility_informations(self,request):
        try:
            informations=self.supplier_quotation_line_items.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching rfq line item utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching rfq line item utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(QUOTATION_PAGES)
    @action(detail=False,methods=['GET'],url_path='supplier-quotation/utils',permission_classes=[IsAuthenticated])
    def get_supplier_quotation_utility_informations(self,request):
        try:
            informations=self.supplier_quotation.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching supplier quotation utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching supplier quotation utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_any_permission(CS_PAGES)
    @action(detail=False,methods=['GET'],url_path='comparision-cs/utils',permission_classes=[IsAuthenticated])
    def get_comparision_cs_utility_informations(self,request):
        try:
            informations=self.comparision_cs.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching comparision cs utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching comparision cs utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)