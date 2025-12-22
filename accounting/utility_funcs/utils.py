from authentication.user_handler import UserHandler
from snapshot.models import (CompanyModelSnapShot,LocationModelSnapshot)

import logging

logger = logging.getLogger(__name__)

class AccountingUtils:
    def __init__(self,request):
        self.request=request
    
    def get_user_company(self):
        '''
        Returns:
        - A tuple of where first value is the Company of the user, and second is the
        list of companies the user is allowed to view (including user's company)

        -(None, All CompanyModelSnapshot) if superuser of ERP or super user of HRM

        OR

        -(user_company,[user_permission_companies])
            where   
                - user_company is the company of the user
                - [user_permission_companies] is the list of companies user is allowed to view through provided permission.
        
        '''
        try:
            user = self.request.user
            all_companies = CompanyModelSnapShot.objects.all()
            if getattr(user, 'is_superuser', False):
                return (None,all_companies)  # Superusers have access to all companies

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_company(user)

            return (None,all_companies)  # For other user types, no specific company
        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise

    def get_user_location(self):
        '''
        Returns:
        - A tuple of where first value is the Working Location of the user, and second is the
        list of locations the user is allowed to view (including user'slocation)

        -(None, All LocationModelSnapshot) if superuser of ERP or super user of HRM

        OR

        -(user_location,[user_permission_location])
            where   
                - user_location is the location of the user
                - [user_permission_locations] is the list of locations user is allowed to view through provided permission.
        
        '''
        try:
            user = self.request.user
            all_locations = LocationModelSnapshot.objects.all()
            if getattr(user, 'is_superuser', False):
                return (None,all_locations)  # Superusers have access to all locations

            if UserHandler.is_HRM_USER(user):
                return UserHandler.get_HRM_user_location(user)

            return (None,all_locations)  # For other user types, no specific location
        except Exception as e:
            logger.error(f"Error getting user location: {str(e)}", exc_info=True)
            raise
    
    def get_all_status_in_model(self):
        try:
            pass
        except Exception as e:
            logger.error(f"Error getting all status for Journal models. {str(e)}",exc_info=True)
            