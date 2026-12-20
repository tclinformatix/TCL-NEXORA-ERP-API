from django.core.exceptions import ValidationError as DjangoValidationError
from ..configuration.utility_funcs.accounting_config_funcs import CompanyAccountingConfigUtils
from rest_framework import viewsets,status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from authentication.permissions import (IsAuthenticated)
import logging
from ..accounts.utility_funcs.account_funcs import AccountUtils
from ..journal.util_funcs.journal_utils import JournalUtils
from ..journal.util_funcs.journal_entry_utils import JournalEntryUtils
from ..journal.util_funcs.journal_entry_line_utils import JournalEntryLineUtils
from system_manager.utils.coa_entity_utils import COAEntityUtils
from permission_manager.decorators import require_hrm_permission
from system_manager.error_flattener import flatten_error

logger=logging.getLogger(__name__)
class AccountingUtilityViewset(viewsets.ViewSet):

    @property
    def accounting_config_utils(self):
        return CompanyAccountingConfigUtils(self.request)
    
    @property
    def account_utils(self):
        return AccountUtils(self.request)
    
    @property
    def journal_utils(self):
        return JournalUtils(self.request)
    
    @property
    def journal_entry_utils(self):
        return JournalEntryUtils(self.request)
    
    @property
    def journal_entry_line_utils(self):
        return JournalEntryLineUtils(self.request)

    @property
    def coa_entity_utils(self):
        return COAEntityUtils(self.request)

    def _utils_response(self, build, label):
        """Run a utils builder: a bad param is a 400, a company out of reach a 403."""
        try:
            return Response(data=build(),status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=status.HTTP_403_FORBIDDEN)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching {label} utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching {label} utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_utility_informations(self,request):
        try:
            informations=self.accounting_config_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=status.HTTP_403_FORBIDDEN)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching accounting config utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching accounting config utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/cost-center/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_cost_center_utility_informations(self,request):
        try:
            informations=self.accounting_config_utils.cost_center_utility_information()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except PermissionDenied as e:
            return Response({'error':flatten_error(e)},status=status.HTTP_403_FORBIDDEN)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching accounting config cost center utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching accounting config cost center utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/tax-code/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_tax_code_utility_informations(self,request):
        return self._utils_response(self.accounting_config_utils.tax_code_utility_information, 'tax code')

    @require_hrm_permission('subledger_policy', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/subledger-policy/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_subledger_policy_utility_informations(self,request):
        return self._utils_response(self.accounting_config_utils.subledger_policy_utility_information, 'subledger policy')

    @require_hrm_permission('subsidiary_entity', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/subsidiary-entity/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_subsidiary_entity_utility_informations(self,request):
        return self._utils_response(self.accounting_config_utils.subsidiary_entity_utility_information, 'subsidiary entity')

    @require_hrm_permission('accounting-configuration', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/gl-config/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_gl_config_utility_informations(self,request):
        return self._utils_response(self.accounting_config_utils.gl_config_utility_information, 'GL config')

    @require_hrm_permission('bank-management', 'view')
    @action(detail=False,methods=['GET'],url_path='accounting-configuration/treasury-config/utils',permission_classes=[IsAuthenticated])
    def get_accounting_configuration_treasury_config_utility_informations(self,request):
        return self._utils_response(self.accounting_config_utils.treasury_config_utility_information, 'treasury config')

    @require_hrm_permission('chart-of-accounts', 'view')
    @action(detail=False,methods=['GET'],url_path='account/utils',permission_classes=[IsAuthenticated])
    def get_account_utility_informations(self,request):
        try:
            informations=self.account_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching account utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching account utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR) 
        
    @require_hrm_permission('voucher-type-management', 'view')
    @action(detail=False,methods=['GET'],url_path='journal/utils',permission_classes=[IsAuthenticated])
    def get_journal_utility_informations(self,request):
        try:
            informations=self.journal_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching journal utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching journal utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False,methods=['GET'],url_path='journal-entries/utils',permission_classes=[IsAuthenticated])
    def get_journal_entry_utility_informations(self,request):
        try:
            informations=self.journal_entry_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching journal entry utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching journal entry utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False,methods=['GET'],url_path='journal-lines/utils',permission_classes=[IsAuthenticated])
    def get_journal_lines_utility_informations(self,request):
        try:
            informations=self.journal_entry_line_utils.utility_informations()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching journal entry line utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching journal entry line utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
    @require_hrm_permission('voucher-management', 'view')
    @action(detail=False,methods=['GET'],url_path='coa-entity/utils',permission_classes=[IsAuthenticated])
    def get_coa_entity_utility_informations(self,request):
        try:
            informations=self.coa_entity_utils.utils()
            return Response(data=informations,status=status.HTTP_200_OK)
        except DjangoValidationError as e:
            return Response({'error': e.messages[0] if getattr(e, 'messages', None) else str(e)}, status=400)
        except Exception as e:
            message = flatten_error(e)
            logger.error(f"Error fetching coa entity utility informations: {message}",exc_info=True)
            return Response({'error':f"Error while fetching coa entity utility informations: {message}"},status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    

 