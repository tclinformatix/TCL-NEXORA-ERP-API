from authentication.user_handler import UserHandler
from snapshot.models import CompanyModelSnapShot

import logging

logger = logging.getLogger(__name__)

class AccountingUtils:
    def __init__(self,request):
        self.request=request
    
    def get_user_company(self):
        '''
        Returns:

        -None if superuser of ERP or super user of HRM

        OR


        -A tuple of
            -user_company
            -user_permission_companies
        
        '''
        try:
            user = self.request.user
            all_company = CompanyModelSnapShot.objects.all()
            if getattr(user, 'is_superuser', False):
                
                return (all_company,all_company)  # Superusers have access to all companies

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_company(user)

            return (all_company,all_company)  # For other user types, no specific company
        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise