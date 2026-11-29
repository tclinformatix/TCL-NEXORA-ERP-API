from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from authentication.permissions import (IsAuthenticated)
from ..utils.asset_category_utils import AssetCategoryUtils
from ..utils.asset_sub_category_utils import AssetSubCategoryUtils
from ..utils.asset_utils import AssetUtils
from ..utils.asset_request.asset_request_utils import AssetRequestUtils
from ..utils.asset_request.asset_sub_category_approval_level_utils import AssetSubCategoryApprovalLevelUtils
from ..utils.asset_assignment_utils import AssetAssignmentUtils
from ..utils.asset_return_request.asset_return_request_utils import AssetReturnRequestUtils
from ..utils.asset_meter_log_utils import AssetMeterLogUtils
from ..utils.asset_fuel_log_utils import AssetFuelLogUtils
from ..utils.asset_work_log_utils import AssetWorkLogUtils
from ..utils.asset_maintainance_plan_utils import AssetMaintenancePlanUtils
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error
import logging

logger=logging.getLogger(__name__)
class AssetManagementUtilityViewset(viewsets.ViewSet):

    @property
    def asset_category_utils(self):
        return AssetCategoryUtils(self.request)
    
    @property
    def asset_sub_category_utils(self):
        return AssetSubCategoryUtils(self.request)
    
    @property
    def asset_utils(self):
        return AssetUtils(self.request)
    
    @property
    def asset_request_utils(self):
        return AssetRequestUtils(self.request)
    
    @property
    def asset_sub_category_approval_level_utils(self):
        return AssetSubCategoryApprovalLevelUtils(self.request)
    
    @property
    def asset_assignment_utils(self):
        return AssetAssignmentUtils(self.request)
    
    @property
    def asset_return_request_utils(self):
        return AssetReturnRequestUtils(self.request)
    
    @property
    def asset_meter_log_utils(self):
        return AssetMeterLogUtils(self.request)
    
    @property
    def asset_fuel_log_utils(self):
        return AssetFuelLogUtils(self.request)
    
    @property
    def asset_work_log_utils(self):
        return AssetWorkLogUtils(self.request)
    
    @property
    def asset_maintainance_plan_utils(self):
        return AssetMaintenancePlanUtils(self.request)

    @require_hrm_permission('asset-category', 'view')
    @action(detail=False,methods=['GET'],url_path='category/utils',permission_classes=[IsAuthenticated])
    def get_asset_category_utility_informations(self,request):
        try:
            informations=self.asset_category_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset category utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset category utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('asset-sub-category', 'view')
    @action(detail=False,methods=['GET'],url_path='sub-category/utils',permission_classes=[IsAuthenticated])
    def get_asset_sub_category_utility_informations(self,request):
        try:
            informations=self.asset_sub_category_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset sub-category utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset sub-category utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('asset', 'view')
    @action(detail=False,methods=['GET'],url_path='asset/utils',permission_classes=[IsAuthenticated])
    def get_asset_utility_informations(self,request):
        try:
            informations=self.asset_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('my-asset-requests', 'view')
    @action(detail=False,methods=['GET'],url_path='my-asset-request/utils',permission_classes=[IsAuthenticated])
    def get_my_asset_request_utility_informations(self,request):
        try:
            informations=self.asset_request_utils.utility_informations_my_asset_request()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset request utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset request utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('all-asset-requests', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-request/utils',permission_classes=[IsAuthenticated])
    def get_asset_request_utility_informations(self,request):
        try:
            informations=self.asset_request_utils.utility_informations_asset_request()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset request utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset request utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('asset-subcategory-signatory', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-sub-category-approval-level/utils',permission_classes=[IsAuthenticated])
    def get_asset_sub_category_approval_level_utility_informations(self,request):
        try:
            informations=self.asset_sub_category_approval_level_utils.utils()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset sub category approval level utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset sub category approval level utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('asset-assignment', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-assignment/utils',permission_classes=[IsAuthenticated])
    def get_asset_assignment_utility_informations(self,request):
        try:
            informations=self.asset_assignment_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset assignment utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset assignment utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('my-asset-return-requests', 'view')
    @action(detail=False,methods=['GET'],url_path='my-asset-return-request/utils',permission_classes=[IsAuthenticated])
    def get_my_asset_return_request_utility_informations(self,request):
        try:
            informations=self.asset_return_request_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching my asset return request utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset return request utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-return-request', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-return-request/utils',permission_classes=[IsAuthenticated])
    def get_asset_return_request_utility_informations(self,request):
        try:
            informations=self.asset_return_request_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset return request utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset return request utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-meter-reading', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-meter-log/utils',permission_classes=[IsAuthenticated])
    def get_asset_meter_log_utility_informations(self,request):
        try:
            informations=self.asset_meter_log_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset meter log utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset meter log utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-fuel-log', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-fuel-log/utils',permission_classes=[IsAuthenticated])
    def get_asset_fuel_log_utility_informations(self,request):
        try:
            informations=self.asset_fuel_log_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset fuel log utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset fuel log utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-work-log', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-work-log/utils',permission_classes=[IsAuthenticated])
    def get_asset_work_log_utility_informations(self,request):
        try:
            informations=self.asset_work_log_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset work log utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset work log utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('asset-maintenance-plan', 'view')
    @action(detail=False,methods=['GET'],url_path='asset-maintainance-plan/utils',permission_classes=[IsAuthenticated])
    def get_asset_maintainance_plan_utility_informations(self,request):
        try:
            informations=self.asset_maintainance_plan_utils.utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Error fetching asset maintainance plan utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching asset maintainance plan utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)