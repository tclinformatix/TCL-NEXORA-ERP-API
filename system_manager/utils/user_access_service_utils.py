from authentication.user_handler import UserHandler
from snapshot.models import (CompanyModelSnapShot,LocationModelSnapshot)
from django.core.cache import cache
from django.core.exceptions import ValidationError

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

    def get_scoped_company(self):
        '''
        Resolve the company a request should be scoped to.

        Honors an explicit company id supplied via the query params
        (`company_uuid` / `company` / `company_id`) or the request body,
        validating that the user is allowed to access it. Falls back to the
        user's own company when none is supplied.

        This enables true multi-company access for users (e.g. HRM/ERP super
        users) whose own company resolves to None but who may operate across
        several companies via the company selector.
        '''
        from system_manager.utils.system_manager_utils import SystemManager

        company_id = (
            self.request.query_params.get('company_uuid')
            or self.request.query_params.get('company')
            or self.request.query_params.get('company_id')
        )
        if not company_id:
            data = getattr(self.request, 'data', None)
            if isinstance(data, dict):
                company_id = data.get('company') or data.get('company_uuid')

        user_company, allowed_companies = self.get_user_company()

        if company_id:
            SystemManager._check_user_company_permission(allowed_companies, company_id)
            try:
                return CompanyModelSnapShot.objects.get(id=company_id)
            except CompanyModelSnapShot.DoesNotExist:
                raise ValidationError("Company not found for the provided id.")

        if not user_company:
            raise ValidationError(
                "Company is required. Please select a company (company_uuid)."
            )
        return user_company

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