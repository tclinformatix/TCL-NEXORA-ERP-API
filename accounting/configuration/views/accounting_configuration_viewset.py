from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError as DRFValidationError
from django.forms import ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError

from ...models import CompanyAccountingConfig
from ..utility_funcs.accounting_config_funcs import CompanyAccountingConfigUtils
from authentication.permissions import IsAuthenticated
import logging
from system_manager.error_flattener import flatten_error
from audit.utils import get_model_class_history
from permission_manager.decorators import require_hrm_permission
from system_manager.utils.company_scope import scoped_get

logger = logging.getLogger(__name__)

class CompanyAccountingConfigViewSet(viewsets.ViewSet):
    """ViewSet for Company Accounting Configuration management"""
    
    @property
    def config_utils(self):
        return CompanyAccountingConfigUtils(self.request)
    
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False, methods=['GET'], url_path='get-configs', permission_classes=[IsAuthenticated])
    def get_configs(self, request):
        """Get all accounting configurations for user's company"""
        try:
            all_configs = self.config_utils.get_configs()
            return Response(
                data=all_configs,
                status=status.HTTP_200_OK
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error fetching configs: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching configurations.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching configs: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=True, methods=['GET'], url_path='get-config', permission_classes=[IsAuthenticated])
    def get_config(self, request, pk):
        """Get specific accounting configuration by ID"""
        try:
            config_obj = scoped_get(request, CompanyAccountingConfig, pk=pk)
            data = self.config_utils.get_particular_config(config_obj)
            return Response(
                data,
                status=status.HTTP_200_OK
            )
        except CompanyAccountingConfig.DoesNotExist:
            logger.error(f"Config with ID {pk} does not exist.", exc_info=True)
            return Response(
                {'error': f"Accounting configuration {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error fetching config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'create')
    @action(detail=False, methods=['POST'], url_path='create-config', permission_classes=[IsAuthenticated])
    def create_config(self, request):
        """Create new accounting configuration (one per company)"""
        try:
            created_config = self.config_utils.create_config()
            return Response(created_config, status=status.HTTP_201_CREATED)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Django Validation error in create config: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.warning(f"DRF Validation error in create config: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in create config: {message}", exc_info=True)
            return Response(
                {"error": f"Configuration already exists or database constraint violated,{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in create config: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while creating configuration {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error while creating config: {message}", exc_info=True)
            return Response(
                {'error': f"An unexpected error occurred: {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'update')
    @action(detail=False, methods=['PUT'], url_path='update-config/(?P<pk>[^/.]+)', permission_classes=[IsAuthenticated])
    def update_config(self, request, pk):
        """Update existing accounting configuration"""
        try:
            updated_config = self.config_utils.update_config(pk=pk)
            return Response(updated_config, status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Django Validation error in create config: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"DRF Validation error in update config: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError as e:
            message=flatten_error(e)
            logger.error(f"Integrity error in update config: {message}", exc_info=True)
            return Response(
                {"error": f"Database constraint violated.{message}"},
                status=status.HTTP_409_CONFLICT
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in update config: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while updating configuration. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in update config: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred: {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'delete')
    @action(detail=True, methods=['DELETE'], url_path='delete-config', permission_classes=[IsAuthenticated])
    def delete_config(self, request, pk=None):
        """Delete accounting configuration"""
        try:
            self.config_utils.delete_config(pk=pk)
            return Response(
                {"message": f"Accounting configuration with ID:{pk} deleted successfully."},
                status=status.HTTP_200_OK
            )
        except DjangoValidationError as e:
            message = flatten_error(e)
            logger.warning(f"Django Validation error in create config: {message}")
            return Response(
                {"error": f"Validation failed: {message}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DRFValidationError as e:
            message = flatten_error(e)
            logger.error(f"DRF Validation error in delete config: {message}", exc_info=True)
            return Response(
                {'error': message},
                status=status.HTTP_400_BAD_REQUEST
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in delete config: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while deleting configuration.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Unexpected error in delete config: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'audit-view')
    @action(detail=True,methods=['GET'],url_path='get-company-accounting-configuration-history', permission_classes=[IsAuthenticated])
    def get_company_accounting_configuration_history(self, request, pk=None):
        try:
            history = self.config_utils.get_company_accounting_config_history(pk=pk)
            return Response(history, status=status.HTTP_200_OK)
        except CompanyAccountingConfig.DoesNotExist:
            logger.warning(f"Company Accounting Configuration with ID {pk} does not exist.")
            return Response(
                {"error": f"Company Accounting Configuration with ID {pk} does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get company accounting configuration history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching company accounting configuration history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get company accounting configuration history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred. {message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @require_hrm_permission('accounting-configuration', 'audit-view-model') 
    @action(detail=False,methods=['GET'],url_path='get-company-accounting-configuration-model-history', permission_classes=[IsAuthenticated])
    def get_company_accounting_configuration_model_history(self,request):
        try:
            company_accounting_configuration_model_history = get_model_class_history(model_class=CompanyAccountingConfig,request=request)
            return Response(company_accounting_configuration_model_history,status=status.HTTP_200_OK)
        except DatabaseError as e:
            message=flatten_error(e)
            logger.error(f"Database error in get company accounting configuration model history: {message}", exc_info=True)
            return Response(
                {"error": f"Database error occurred while fetching company accounting configuration model history.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        except Exception as e:
            message=flatten_error(e)
            logger.error(f"Unexpected error in get company accounting configuration model history: {message}", exc_info=True)
            return Response(
                {"error": f"An unexpected error occurred.{message}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )