from authentication.user_handler import UserHandler
from snapshot.models import (CompanyModelSnapShot,LocationModelSnapshot)
from django.core.cache import cache

import logging

logger = logging.getLogger(__name__)

CACHE_TIMEOUT = 60 * 30 # 30 minutes

class UserAccessServiceUtils:
    def __init__(self,request):
        self.request=request
    
    def get_user_company(self):
        '''
        Cached for better performance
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
            cache_key = f"user_company_{user.id}"

            cached = cache.get(cache_key)
            if cached is not None:
                return cached

            all_companies = list(CompanyModelSnapShot.objects.all())

            # ERP super user
            if getattr(user, 'is_superuser', False):
                result = (None, all_companies)

            # HRM User
            elif UserHandler.is_HRM_USER(user):
                user_company, companies = UserHandler.get_HRM_user_company(user)
                result = (user_company, list(companies))
            # User already authenticated, so must be HRM super user
            else:
                result = (None, all_companies)

            cache.set(cache_key, result, CACHE_TIMEOUT)
            return result

        except Exception as e:
            logger.error(f"Error getting user company: {str(e)}", exc_info=True)
            raise

    def get_user_location(self):
        '''
        Cached for Better performance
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
            cache_key = f"user_location_{user.id}"

            cached = cache.get(cache_key)
            if cached is not None:
                return cached

            all_locations = list(LocationModelSnapshot.objects.all())

            if getattr(user, 'is_superuser', False):
                result = (None, all_locations)

            elif UserHandler.is_HRM_USER(user):
                user_location, locations = UserHandler.get_HRM_user_location(user)
                result = (user_location, list(locations))

            else:
                result = (None, all_locations)

            cache.set(cache_key, result, CACHE_TIMEOUT)
            return result

        except Exception as e:
            logger.error(f"Error getting user location: {str(e)}", exc_info=True)
            raise