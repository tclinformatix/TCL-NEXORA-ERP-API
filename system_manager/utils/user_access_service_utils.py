from authentication.user_handler import UserHandler
from snapshot.models import (CompanyModelSnapShot,LocationModelSnapshot)
from django.core.cache import cache
from django.core.exceptions import ValidationError

import logging

logger = logging.getLogger(__name__)

CACHE_TIMEOUT = 60 * 30 # 30 minutes

# Bumped whenever the cached payload shape changes, so entries written by an
# older revision are ignored instead of misread.
CACHE_VERSION = 'v2'



def _access_cache_key(kind, user):
    """
    Keyed by HRM's permission version and the login (sid) as well as the user,
    so a change to someone's company/location access in HRM, or a new login,
    is seen at once instead of after the 30-minute timeout.
    """
    from authentication.session_context import current_sid
    from permission_manager.client import HRMPermissionClient

    try:
        version = HRMPermissionClient.get_permission_version()
    except Exception:
        version = 0
    sid = getattr(user, 'sid', '') or current_sid()
    return f"user_{kind}_{CACHE_VERSION}_{user.id}_p{version}_s{sid}"


#: Attribute on the Django request holding this request's resolved access, so
#: the dozens of utils instantiated per request resolve it once between them.
REQUEST_MEMO_ATTR = '_erp_user_access_memo'


class UserAccessServiceUtils:
    def __init__(self,request):
        self.request=request

    def _request_memo(self):
        # DRF's Request proxies attribute reads to the Django request but sets
        # attributes on itself; store on the Django request so both views share it.
        holder = getattr(self.request, '_request', self.request)
        memo = getattr(holder, REQUEST_MEMO_ATTR, None)
        if memo is None:
            memo = {}
            try:
                setattr(holder, REQUEST_MEMO_ATTR, memo)
            except AttributeError:
                pass
        return memo

    def _memoized(self, kind, compute):
        memo = self._request_memo()
        key = (kind, getattr(self.request.user, 'id', None))
        if key not in memo:
            memo[key] = compute()
        own, allowed = memo[key]
        return (own, list(allowed))

    # ── Cache (de)serialization ────────────────────────────────────────────────
    # The Redis cache is configured with a JSON serializer, so only plain data
    # can be stored — model instances raise
    # "Object of type CompanyModelSnapShot is not JSON serializable" on set().
    # Cache primary keys instead and re-hydrate them on read.

    @staticmethod
    def _dump_access(result):
        '''Turn a (own_object, [objects]) tuple into a JSON-safe payload.'''
        own, allowed = result
        return {
            'own': str(own.pk) if own is not None else None,
            'allowed': [str(obj.pk) for obj in allowed],
        }

    @staticmethod
    def _load_access(model, payload):
        '''
        Rebuild a (own_object, [objects]) tuple from a cached payload.

        Returns None when the payload is malformed or refers to rows that no
        longer exist, so the caller recomputes instead of serving stale data.
        '''
        if not isinstance(payload, dict) or 'allowed' not in payload:
            return None

        own_pk = payload.get('own')
        allowed_pks = payload.get('allowed') or []
        if not isinstance(allowed_pks, list):
            return None

        wanted = set(allowed_pks)
        if own_pk:
            wanted.add(own_pk)

        try:
            objects = {str(obj.pk): obj for obj in model.objects.filter(pk__in=wanted)}
        except (ValueError, TypeError, ValidationError):
            # Unusable pk in the payload — treat the whole entry as a miss.
            return None

        if own_pk and own_pk not in objects:
            return None
        if any(pk not in objects for pk in allowed_pks):
            return None

        own = objects[own_pk] if own_pk else None
        # Preserve the order the entries were cached in.
        return (own, [objects[pk] for pk in allowed_pks])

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
        return self._memoized('company', self._get_user_company)

    def _get_user_company(self):
        try:
            user = self.request.user
            cache_key = _access_cache_key('company', user)

            cached = cache.get(cache_key)
            if cached is not None:
                hydrated = self._load_access(CompanyModelSnapShot, cached)
                if hydrated is not None:
                    return hydrated
                cache.delete(cache_key)

            # ERP super user
            if getattr(user, 'is_superuser', False):
                result = (None, list(CompanyModelSnapShot.objects.all()))

            # HRM User
            elif UserHandler.is_HRM_USER(user):
                user_company, companies = UserHandler.get_HRM_user_company(user)
                result = (user_company, list(companies))
            # User already authenticated, so must be HRM super user
            else:
                result = (None, list(CompanyModelSnapShot.objects.all()))

            cache.set(cache_key, self._dump_access(result), CACHE_TIMEOUT)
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
                company_id = data.get('company') or data.get('company_uuid') or data.get('company_id')

        user_company, allowed_companies = self.get_user_company()

        if company_id:
            SystemManager._check_user_company_permission(allowed_companies, company_id)
            # The permission check just proved it is in the hydrated list.
            for company in allowed_companies:
                if str(company.id) == str(company_id):
                    return company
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
        return self._memoized('location', self._get_user_location)

    def _get_user_location(self):
        try:
            user = self.request.user
            cache_key = _access_cache_key('location', user)

            cached = cache.get(cache_key)
            if cached is not None:
                hydrated = self._load_access(LocationModelSnapshot, cached)
                if hydrated is not None:
                    return hydrated
                cache.delete(cache_key)

            if getattr(user, 'is_superuser', False):
                result = (None, list(LocationModelSnapshot.objects.all()))

            elif UserHandler.is_HRM_USER(user):
                user_location, locations = UserHandler.get_HRM_user_location(user)
                result = (user_location, list(locations))

            else:
                result = (None, list(LocationModelSnapshot.objects.all()))

            cache.set(cache_key, self._dump_access(result), CACHE_TIMEOUT)
            return result

        except Exception as e:
            logger.error(f"Error getting user location: {str(e)}", exc_info=True)
            raise