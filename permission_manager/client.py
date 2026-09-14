"""
ERP Permission Client for HRM Service Integration

This module provides a robust permission client that communicates with the HRM
backend to check user permissions. It implements secure service-to-service
communication with HMAC signatures and provides comprehensive caching.

Key Features:
- HMAC-SHA256 signed requests to HRM service
- Multi-level caching (user permissions, feature checks)
- Automatic fallback to cache when HRM service is unavailable
- Company/Location-based permission filtering
- Comprehensive error handling
- Detailed logging for debugging

Permission Check Flow:
1. Check cache for user permissions (if available)
2. If cache miss, request permissions from HRM service
3. Cache the result for future requests
4. If HRM service is down, use cached data if available
5. Return permission check results

Performance:
- Cached checks: < 1ms
- Network checks: 50-200ms
- Fallback to cache on HRM service failure ensures system availability
"""

import requests
import hashlib
import hmac
import time
import json
import logging
from django.conf import settings
from django.core.cache import cache
from typing import List, Dict, Optional, Set

from authentication.http_session import get_session
from authentication.local_cache import LocalTTLCache

logger = logging.getLogger(__name__)

# Actions whose consequences are irreversible or financial. These must never be
# authorised from a stale fallback cache entry while HRM is unreachable.
HIGH_CONSEQUENCE_ACTIONS = frozenset({
    'delete', 'approve', 'reject', 'post', 'release', 'reverse',
    'finalize', 'mark-as-pay', 'freeze', 'baseline', 'override',
})

# How long the locally cached copy of HRM's permission version is trusted.
# This, not PERMISSION_CACHE_TTL, is the real revocation latency.
VERSION_CACHE_KEY = 'erp_perm_version'
VERSION_CACHE_TTL = 30

# When the version entry expires, only the worker holding this lock asks HRM;
# the rest keep using the last known version instead of all calling at once.
VERSION_REFRESH_LOCK_KEY = f'{VERSION_CACHE_KEY}:refreshing'
VERSION_REFRESH_LOCK_TTL = 5

# ERP company UUID -> HRM company id. The mapping never changes for a snapshot,
# and it was being looked up with a query on every permission check.
_hrm_company_ids = LocalTTLCache(maxsize=1024, ttl=3600)


def resolve_hrm_user_id(user):
    """
    The identifier HRM should be asked about.

    Call sites used three different ones for the same person —
    `request.user.username`, `request.user.id` and `user.employee_id` — which
    produced three separate cache entries and, because HRM only ever resolved
    usernames, made two of the three deny unconditionally. Everything funnels
    through here now.
    """
    if user is None:
        return None
    username = getattr(user, 'username', None)
    if username:
        return username
    employee_id = getattr(user, 'employee_id', None)
    if employee_id:
        return employee_id
    return getattr(user, 'pk', None) or getattr(user, 'id', None)


class UnknownCompany(LookupError):
    """An ERP company id with no counterpart in HRM."""


def resolve_hrm_company_id(company_id):
    """
    The company id HRM should be asked about.

    ERP addresses a company by `CompanyModelSnapShot.id`, a local UUID; HRM
    knows only its own integer pk, which the snapshot carries as
    `reference_id`. The UUID used to be forwarded unchanged, so every
    company-scoped question was asked about a company HRM has never heard of.

    Returns `None` for "no company" (an unscoped question), and raises
    `UnknownCompany` when an id was given but cannot be mapped -- callers must
    fail safe rather than silently widen the question to every company.
    """
    if company_id in (None, ''):
        return None

    # Already an HRM id (int, or the digits of one).
    try:
        return int(company_id)
    except (TypeError, ValueError):
        pass

    cached = _hrm_company_ids.get(str(company_id))
    if cached is not None:
        return cached

    from snapshot.models import CompanyModelSnapShot

    reference_id = CompanyModelSnapShot.objects.filter(
        pk=company_id, reference_source='hrm',
    ).values_list('reference_id', flat=True).first()

    if reference_id is None:
        raise UnknownCompany(f"No company snapshot for {company_id!r}")

    try:
        hrm_company_id = int(reference_id)
    except (TypeError, ValueError):
        raise UnknownCompany(
            f"Company snapshot {company_id!r} has a non-numeric reference_id {reference_id!r}"
        )
    # Only successful mappings are kept, so a company synced a moment from now
    # still resolves on the next call.
    _hrm_company_ids.set(str(company_id), hrm_company_id)
    return hrm_company_id

class PermissionError(Exception):
    """
    Custom exception for permission-related errors
    
    Attributes:
        message (str): Human-readable error description
        status_code (int): HTTP status code
    """
    
    def __init__(self, message, status_code=403):
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)
    
    def __str__(self):
        return f"PermissionError({self.status_code}): {self.message}"
    
class HRMPermissionClient:
    """
    Client for communicating with HRM permission service
    
    This class provides methods to check permissions by communicating with
    the HRM backend's permission API. It handles caching, fallback strategies,
    and comprehensive error handling.
    
    Configuration Requirements (settings.py):
        - HRM_API_BASE_URL: Base URL of HRM service, including the `/api/` segment
        - SERVICE_NAME: Name of this service
        - SERVICE_AUTH_SECRET: Shared secret for HMAC signing
        - PERMISSION_REQUEST_TIMEOUT: Request timeout (default: 10s)
        - PERMISSION_CACHE_TTL: Cache duration (default: 300s = 5 minutes)
        - PERMISSION_CACHE_FALLBACK_TTL: Extended cache for fallback (default: 3600s = 1 hour)
    
    Thread Safety:
        All methods are thread-safe and can be called concurrently.
    """
    
    # Cache key prefixes for different types of permission data
    CACHE_PREFIX_USER_PERMISSIONS = "erp_perm_user"
    CACHE_PREFIX_FEATURE_CHECK = "erp_perm_check"
    CACHE_PREFIX_USER_COMPANIES = "erp_perm_companies"
    
    @staticmethod
    def _generate_signature(service_name: str, timestamp: str, body: str) -> str:
        """
        Generate HMAC-SHA256 signature for service authentication
        
        Args:
            service_name: Name of the requesting service
            timestamp: Unix timestamp as string
            body: JSON request body as string
        
        Returns:
            Hexadecimal HMAC-SHA256 signature
        """
        try:
            service_secret = settings.SERVICE_AUTH_SECRET
            if not service_secret:
                raise AttributeError("SERVICE_AUTH_SECRET not configured")
            message = f"{service_name}:{timestamp}:{body}"
            signature = hmac.new(
                service_secret.encode('utf-8'),
                message.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
            
            logger.debug(f"Generated signature for service: {service_name}")
            return signature
            
        except Exception as e:
            logger.error(f"Failed to generate signature: {str(e)}")
            raise
    
    @classmethod
    def _get_cache_key(cls, key_type: str, *args) -> str:
        """
        Generate cache key for permission data
        
        Args:
            key_type: Type of cache key (user_permissions, feature_check, etc.)
            *args: Additional arguments to create unique key
        
        Returns:
            Cache key string
        """
        key_components = [key_type] + [str(arg) for arg in args]
        key_data = ":".join(key_components)
        # Full digest, not the first 16 hex chars: a collision here returns a
        # WRONG authorization decision rather than an error.
        key_hash = hashlib.sha256(key_data.encode('utf-8')).hexdigest()

        # HRM's permission version is embedded so that any change over there
        # retires every key here. Without it, revocation took up to
        # PERMISSION_CACHE_TTL (5 min) — or PERMISSION_CACHE_FALLBACK_TTL
        # (1 hour) if HRM was unreachable — to take effect.
        return f"{key_type}:v{cls.get_permission_version()}:{key_hash}"

    @classmethod
    def get_permission_version(cls) -> int:
        """
        HRM's global permission version, cached briefly.

        Every cache key embeds this, so when anything changes in HRM the whole
        local cache is retired at the next version refresh. That bounds
        revocation latency at VERSION_CACHE_TTL (30s) instead of
        PERMISSION_CACHE_TTL (5 min), without needing a webhook whose delivery
        we would have to guarantee.
        """
        version = cache.get(VERSION_CACHE_KEY)
        if version is not None:
            return version

        last = cache.get(f"{VERSION_CACHE_KEY}:last")
        locked = cache.add(VERSION_REFRESH_LOCK_KEY, 1, VERSION_REFRESH_LOCK_TTL)
        if not locked and last is not None:
            # Another worker is already asking HRM; its answer lands within
            # seconds, and until then the last known version is still correct.
            return last

        try:
            response = cls._make_hrm_request('permission-check/version/', {})
            if response is not None and 'version' in response:
                version = response['version']
            else:
                # HRM unreachable: hold the last known version so existing entries
                # stay usable, rather than stampeding a full cache miss.
                version = last or 1

            cache.set(VERSION_CACHE_KEY, version, VERSION_CACHE_TTL)
            cache.set(f"{VERSION_CACHE_KEY}:last", version, None)
            return version
        finally:
            if locked:
                cache.delete(VERSION_REFRESH_LOCK_KEY)

    @classmethod
    def clear_user_cache(cls, user_id) -> None:
        """
        Drop cached permission data for one user.

        `permission_manager.utils.clear_user_permission_cache` has always called
        this, but it did not exist — every call raised AttributeError, so there
        was no working invalidation path at all.
        """
        keys = [
            cls._get_cache_key(cls.CACHE_PREFIX_USER_PERMISSIONS, user_id, ''),
            cls._get_cache_key(cls.CACHE_PREFIX_USER_COMPANIES, user_id),
        ]
        keys += [f"{key}:fallback" for key in list(keys)]
        cache.delete_many(keys)

        # Feature-check entries are keyed by (user, feature, action, company) and
        # cannot be enumerated. Forcing a version refresh retires them instead.
        cache.delete(VERSION_CACHE_KEY)
        logger.info("Cleared ERP permission cache for user %s", user_id)

    @classmethod
    def _make_hrm_request(cls, endpoint: str, data: dict) -> Optional[dict]:
        """
        Make authenticated request to HRM service
        
        Args:
            endpoint: API endpoint (e.g., 'permission-check/check-user-permission/')
            data: Request payload
        
        Returns:
            Response data as dict, or None if request fails
        """
        try:
            # Validate configuration
            if not hasattr(settings, 'HRM_API_BASE_URL') or not settings.HRM_API_BASE_URL:
                logger.error("HRM_API_BASE_URL not configured")
                return None
            
            # Build full URL
            hrm_url = f"{settings.HRM_API_BASE_URL}service_permission/{endpoint}"
            
            # Prepare signed request
            timestamp = str(time.time())
            body = json.dumps(data)
            
            signature = cls._generate_signature(
                settings.SERVICE_NAME,
                timestamp,
                body
            )
            headers = {
                'Content-Type': 'application/json',
                'X-Service-Name': settings.SERVICE_NAME,
                'X-Service-Signature': signature,
                'X-Timestamp': timestamp,
                'User-Agent': f'{settings.SERVICE_NAME}-PermissionClient/1.0'
            }
            
            # Make request
            timeout = getattr(settings, 'PERMISSION_REQUEST_TIMEOUT', 10)
            
            logger.debug(f"Making HRM permission request to: {hrm_url}")
            
            response = get_session().post(
                hrm_url,
                headers=headers,
                data=body,
                timeout=timeout,
                verify=True
            )
            
            logger.debug(f"HRM response status: {response.status_code}")
            
            if response.status_code == 200:
                return response.json()
            else:
                logger.warning(f"HRM request failed: {response.status_code} - {response.text[:200]}")
                return None
                
        except requests.exceptions.Timeout:
            logger.error(f"HRM service request timeout")
            return None
            
        except requests.exceptions.ConnectionError as e:
            logger.error(f"HRM service connection error: {str(e)}")
            return None
            
        except Exception as e:
            logger.error(f"HRM service request error: {str(e)}", exc_info=True)
            return None
    
    @classmethod
    def check_user_permission(
        cls,
        user_id: int,
        feature: str,
        action: str,
        # Optional, and defaulted: an unscoped check is the norm here (no view in
        # the codebase passes `company_field`), and having no default meant
        # `require_any_permission` — which omits it — raised TypeError into a bare
        # `except`, denying every caller silently.
        company_id: Optional[int] = None,
        location_id: Optional[int] = None,
        use_cache: bool = True
    ) -> bool:
        """
        Check if user has permission to perform action on feature
        
        This is the main method for permission checking. It checks cache first,
        then queries HRM service if needed.
        
        Args:
            user_id: User ID from HRM system
            feature: Feature name (e.g., 'Projects', 'Invoices')
            action: Action name (e.g., 'create', 'view', 'update', 'delete')
            company_id: company ID for company-specific permissions
            location_id: Optional location ID for location-specific permissions
            use_cache: Whether to use cached results (default: True)
        
        Returns:
            True if user has permission, False otherwise
        
        Example:
            has_perm = HRMPermissionClient.check_user_permission(
                user_id=123,
                feature='Projects',
                action='create',
                company_id=5
            )
        """
        # Translate before the cache key is built, so the same company asked
        # about by either id space lands on one entry rather than two.
        try:
            company_id = resolve_hrm_company_id(company_id)
        except UnknownCompany as exc:
            logger.error(f"Permission check denied, unmappable company: {exc} (user: {user_id})")
            return False

        # Build cache key
        cache_key = cls._get_cache_key(
            cls.CACHE_PREFIX_FEATURE_CHECK,
            # location_id is deliberately not part of the key: HRM's
            # check-permission handler never reads it, so including it just
            # multiplied identical decisions across locations.
            user_id, feature, action, company_id or ''
        )
        # Check cache first
        if use_cache:
            cached_result = cache.get(cache_key)
            if cached_result is not None:
                logger.debug(f"Permission check cache hit: {feature}.{action} for user {user_id}")
                return cached_result
        
        logger.debug(f"Permission check cache miss, checking with HRM: {feature}.{action} for user {user_id}")
        # Prepare request data
        request_data = {
            'user_id': user_id,
            'feature_name': feature,
            'action_name': action
        }
        
        if company_id:
            request_data['company_id'] = company_id
        
        if location_id:
            request_data['location_id'] = location_id
        
        # Make request to HRM
        response = cls._make_hrm_request('permission-check/check-permission/', request_data)
        # Handle response
        if response is not None:
            has_permission = response.get('has_permission', False)
            # Cache the result
            cache_ttl = getattr(settings, 'PERMISSION_CACHE_TTL', 300)
            cache.set(cache_key, has_permission, cache_ttl)
            
            # Also set with extended TTL for fallback
            fallback_ttl = getattr(settings, 'PERMISSION_CACHE_FALLBACK_TTL', 3600)
            cache.set(f"{cache_key}:fallback", has_permission, fallback_ttl)
            
            logger.info(f"Permission check result: {has_permission} for {feature}.{action} (user: {user_id})")
            return has_permission
        else:
            # HRM service unavailable - try fallback cache.
            # Never let a stale entry authorise an irreversible or financial
            # action: if HRM is down we cannot know it wasn't just revoked.
            if action in HIGH_CONSEQUENCE_ACTIONS:
                logger.error(
                    f"Refusing high-consequence action from fallback cache: "
                    f"{feature}.{action} (user: {user_id}); HRM unavailable"
                )
                return False

            fallback_result = cache.get(f"{cache_key}:fallback")
            if fallback_result is not None:
                logger.warning(f"Using fallback cache for permission check: {feature}.{action} (user: {user_id})")
                return fallback_result
            # No cache available - deny by default (fail closed)
            logger.error(f"Permission check failed: HRM unavailable and no cache (user: {user_id}, {feature}.{action})")
            return False

    
    @classmethod
    def get_user_permissions(
        cls,
        user_id: int,
        company_id: int,
        use_cache: bool = True
    ) -> Dict[str, List[str]]:
        """
        Get all permissions for a user
        
        Args:
            user_id: User ID from HRM system
            company_id: company ID for filtering
            use_cache: Whether to use cached results
        
        Returns:
            Dictionary mapping features to list of actions:
            {
                'Projects': ['create', 'view', 'update'],
                'Invoices': ['view', 'export'],
                ...
            }
        
        Example:
            permissions = HRMPermissionClient.get_user_permissions(user_id=123)
            if 'create' in permissions.get('Projects', []):
                # User can create projects
        """
        
        try:
            company_id = resolve_hrm_company_id(company_id)
        except UnknownCompany as exc:
            logger.error(f"No permissions returned, unmappable company: {exc} (user: {user_id})")
            return {}

        cache_key = cls._get_cache_key(
            cls.CACHE_PREFIX_USER_PERMISSIONS,
            user_id, company_id or ''
        )
        
        # Check cache
        if use_cache:
            cached_result = cache.get(cache_key)
            if cached_result is not None:
                logger.debug(f"User permissions cache hit for user {user_id}")
                return cached_result
        
        logger.debug(f"User permissions cache miss, fetching from HRM for user {user_id}")
        
        # Prepare request
        request_data = {'user_id': user_id}
        if company_id:
            request_data['company_id'] = company_id
        
        # Make request
        response = cls._make_hrm_request('permission-check/get-user-permissions/', request_data)
        
        if response is not None:
            permissions = response.get('permissions', {})
            
            # Cache the result
            cache_ttl = getattr(settings, 'PERMISSION_CACHE_TTL', 300)
            cache.set(cache_key, permissions, cache_ttl)
            
            # Also set fallback cache
            fallback_ttl = getattr(settings, 'PERMISSION_CACHE_FALLBACK_TTL', 3600)
            cache.set(f"{cache_key}:fallback", permissions, fallback_ttl)
            
            logger.info(f"Fetched {len(permissions)} features for user {user_id}")
            return permissions
        else:
            # Try fallback cache
            fallback_result = cache.get(f"{cache_key}:fallback")
            if fallback_result is not None:
                logger.warning(f"Using fallback cache for user permissions (user: {user_id})")
                return fallback_result
            
            logger.error(f"Failed to get user permissions: HRM unavailable and no cache (user: {user_id})")
            return {}
    
    @classmethod
    def get_users_with_permission(
        cls,
        feature: str,
        action: str,
        company_id: int,
        use_cache: bool = True
    ) -> List[int]:
        """
        Get all users who have a specific permission
        
        Args:
            feature: Feature name
            action: Action name
            company_id: Optional company ID for filtering
            use_cache: Whether to use cached results
        
        Returns:
            List of user IDs who have the permission
        
        Example:
            user_ids = HRMPermissionClient.get_users_with_permission(
                feature='Projects',
                action='approve'
            )
        """
        
        cache_key = cls._get_cache_key(
            'erp_perm_users_with',
            feature, action, company_id or ''
        )
        
        # Check cache
        if use_cache:
            cached_result = cache.get(cache_key)
            if cached_result is not None:
                logger.debug(f"Users with permission cache hit: {feature}.{action}")
                return cached_result
        
        logger.debug(f"Users with permission cache miss: {feature}.{action}")
        
        # Prepare request
        request_data = {
            'feature': feature,
            'action': action,
        }
        if company_id:
            request_data['company_id'] = company_id
        
        # Make request
        response = cls._make_hrm_request('permission-check/get-users-with-permission/', request_data)
        
        if response is not None:
            user_ids = response.get('user_ids', [])
            
            # Cache the result (longer TTL since this changes less frequently)
            cache_ttl = getattr(settings, 'PERMISSION_CACHE_TTL', 300) * 2
            cache.set(cache_key, user_ids, cache_ttl)
            # The fallback key was read below but never written, so every outage
            # returned an empty approver list instead of the last known one.
            fallback_ttl = getattr(settings, 'PERMISSION_CACHE_FALLBACK_TTL', 3600)
            cache.set(f"{cache_key}:fallback", user_ids, fallback_ttl)

            logger.info(f"Found {len(user_ids)} users with {feature}.{action}")
            return user_ids
        else:
            # Try fallback cache
            fallback_result = cache.get(f"{cache_key}:fallback")
            if fallback_result is not None:
                logger.warning(f"Using fallback cache for users with permission: {feature}.{action}")
                return fallback_result
            
            logger.error(f"Failed to get users with permission: {feature}.{action}")
            return []
        
    @classmethod
    def get_user_companies_and_locations(
        cls,
        user_id: int,
        use_cache: bool = True
    ) -> Dict[str, List[int]]:
        """
        Get companies and locations the user has access to
        
        Args:
            user_id: User ID from HRM system
            use_cache: Whether to use cached results
        
        Returns:
            Dictionary with company_ids and location_ids:
            {
                'company_ids': [1, 2, 3],
                'location_ids': [10, 11, 12]
            }
        """
        
        cache_key = cls._get_cache_key(
            cls.CACHE_PREFIX_USER_COMPANIES,
            user_id
        )
        
        # Check cache
        if use_cache:
            cached_result = cache.get(cache_key)
            if cached_result is not None:
                logger.debug(f"User companies cache hit for user {user_id}")
                return cached_result
        
        logger.debug(f"User companies cache miss for user {user_id}")
        
        # Prepare request
        request_data = {'user_id': user_id}
        
        # Make request
        response = cls._make_hrm_request('permission-check/get-user-companies-locations/', request_data)
        
        if response is not None:
            companies_data = {
                'company_ids': response.get('company_ids', []),
                'location_ids': response.get('location_ids', [])
            }
            
            # Cache the result
            cache_ttl = getattr(settings, 'PERMISSION_CACHE_TTL', 300)
            cache.set(cache_key, companies_data, cache_ttl)
            
            # Fallback cache
            fallback_ttl = getattr(settings, 'PERMISSION_CACHE_FALLBACK_TTL', 3600)
            cache.set(f"{cache_key}:fallback", companies_data, fallback_ttl)
            
            return companies_data
        else:
            # Try fallback
            fallback_result = cache.get(f"{cache_key}:fallback")
            if fallback_result is not None:
                logger.warning(f"Using fallback cache for user companies (user: {user_id})")
                return fallback_result
            
            logger.error(f"Failed to get user companies (user: {user_id})")
            return {'company_ids': [], 'location_ids': []}