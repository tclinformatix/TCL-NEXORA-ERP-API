"""
ERP Authentication Client for HRM Service Integration

This module provides a robust authentication client that communicates with the HRM
backend to validate JWT tokens. It implements secure service-to-service authentication
using HMAC signatures and provides comprehensive error handling and caching.

Key Features:
- HMAC-SHA256 signed requests to HRM service
- Redis caching for performance optimization
- Comprehensive error handling with specific error types
- Retry logic with exponential backoff
- Request timeout management
- Detailed logging for debugging and monitoring

Authentication Flow:
1. Generate HMAC signature using service credentials
2. Send signed request to HRM token validation endpoint
3. Process response and handle errors appropriately
4. Cache successful validations to reduce latency
5. Return structured user data or raise appropriate exceptions
"""

import base64
import requests
import hashlib
import hmac
import time
import json
import logging
from django.conf import settings
from django.core.cache import cache

from .http_session import get_session
from .local_cache import LocalTTLCache

# Configure logging for authentication events
logger = logging.getLogger(__name__)

# Every authenticated request validates its token, so even a Redis hit — a round
# trip to a remote server plus JSON/zlib decoding — is paid constantly. A short
# per-process layer in front of Redis absorbs the repeats of a busy session.
LOCAL_AUTH_CACHE_TTL = 30
_local_auth_cache = LocalTTLCache(maxsize=4096, ttl=LOCAL_AUTH_CACHE_TTL)


def _seconds_until_expiry(token):
    """
    Seconds left before the JWT's `exp`, or None if it cannot be read.

    Decoded without verification: HRM has already verified the token, and this
    is only used to stop a cached validation from outliving the token itself.
    """
    try:
        payload_segment = token.split('.')[1]
        padded = payload_segment + '=' * (-len(payload_segment) % 4)
        exp = json.loads(base64.urlsafe_b64decode(padded)).get('exp')
        return int(exp - time.time()) if exp else None
    except (IndexError, ValueError, TypeError, AttributeError):
        return None


class AuthenticationError(Exception):
    """
    Custom exception class for authentication-related errors
    
    This exception is raised when authentication fails for any reason,
    providing structured error information including HTTP status codes
    and descriptive error messages.
    
    Attributes:
        message (str): Human-readable error description
        status_code (int): HTTP status code associated with the error
    
    Common Status Codes:
        401: Authentication failed (invalid token, expired, etc.)
        403: Authorization failed (insufficient permissions)
        503: Service unavailable (HRM service down, network issues)
        500: Internal server error
    """
    
    def __init__(self, message, status_code=401):
        """
        Initialize AuthenticationError with message and status code
        
        Args:
            message (str): Descriptive error message
            status_code (int, optional): HTTP status code. Defaults to 401.
        """
        self.message = message
        self.status_code = status_code
        super().__init__(self.message)
    
    def __str__(self):
        return f"AuthenticationError({self.status_code}): {self.message}"


class HRMAuthClient:
    """
    Client class for communicating with HRM authentication service
    
    This class provides methods to validate JWT tokens by communicating with
    the HRM backend's token validation endpoint. It handles service-to-service
    authentication, request signing, caching, and error handling.
    
    Configuration Requirements (settings.py):
        - HRM_AUTH_URL: URL of HRM token validation endpoint
        - SERVICE_NAME: Name of this service (must be in HRM's ALLOWED_SERVICES)
        - SERVICE_AUTH_SECRET: Shared secret for HMAC signing
        - AUTH_REQUEST_TIMEOUT: Request timeout in seconds
        - AUTH_CACHE_TTL: Cache time-to-live in seconds
    
    Thread Safety:
        All methods are thread-safe and can be called concurrently from
        multiple threads or processes.
    """
    
    @staticmethod
    def _generate_signature(service_name, timestamp, body):
        """
        Generate HMAC-SHA256 signature for service authentication
        
        This method creates a secure signature that proves the request originates
        from an authorized service. The signature is generated using the formula:
        HMAC-SHA256(service_secret, "service_name:timestamp:body")
        
        Args:
            service_name (str): Name of the requesting service
            timestamp (str): Unix timestamp as string
            body (str): JSON request body as string
        
        Returns:
            str: Hexadecimal HMAC-SHA256 signature
        
        Raises:
            AttributeError: If SERVICE_AUTH_SECRET is not configured
            
        Security Notes:
            - The signature includes timestamp to prevent replay attacks
            - The entire request body is included to ensure integrity
            - Uses constant-time comparison on receiving end to prevent timing attacks
        """
        try:
            service_secret = settings.SERVICE_AUTH_SECRET
            if not service_secret:
                raise AttributeError("SERVICE_AUTH_SECRET not configured")
            
            # Create message string: service_name:timestamp:body
            message = f"{service_name}:{timestamp}:{body}"
            
            # Generate HMAC-SHA256 signature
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
    
    @staticmethod
    def _get_cache_key(token):
        """
        Generate secure cache key for JWT token
        
        This method creates a cache key by hashing the JWT token with SHA256.
        This approach provides:
        - Security: Original token is not stored in cache key
        - Uniqueness: Each token gets a unique cache entry
        - Consistency: Same token always generates same key
        
        Args:
            token (str): JWT token string
        
        Returns:
            str: Cache key in format "erp_auth:{sha256_hash}"
        
        Cache Key Format:
            "erp_auth:{64_char_hex_hash}"
            
        Example:
            "erp_auth:a1b2c3d4e5f6..."
        """
        if not token:
            raise ValueError("Token cannot be empty")
        
        # Generate SHA256 hash of token
        token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
        cache_key = f"erp_auth:{token_hash}"
        
        logger.debug(f"Generated cache key: {cache_key[:20]}...")
        return cache_key
    
    @staticmethod
    def _cache_ttl_for(token, ttl):
        """`ttl`, shortened so a cached validation never outlives the token."""
        remaining = _seconds_until_expiry(token)
        return ttl if remaining is None else min(ttl, remaining)

    @classmethod
    def validate_token(cls, token):
        """
        Validate JWT token with HRM service
        
        This is the main method for token validation. It implements a complete
        authentication flow with caching, error handling, and service communication.
        
        Process Flow:
        1. Validate input parameters
        2. Check cache for existing validation result
        3. Prepare signed request to HRM service
        4. Send request with timeout and retry logic
        5. Process response and handle errors
        6. Cache successful validation results
        7. Return structured user data
        
        Args:
            token (str): JWT token string to validate
        
        Returns:
            dict: User data from HRM service containing:
                - valid (bool): True if token is valid
                - user_id (int): User ID from database
                - username (str): User's username
                - employee_id (str): Employee ID if available
                - is_admin (bool): Admin status
                - is_blocked (bool): Account blocked status
                - is_verified (bool): Email verification status
                - is_staff (bool): Staff status
                - is_superuser (bool): Superuser status
                - is_active (bool): Account active status
                - permissions (list): List of user permissions
                - groups (list): List of user groups
        
        Raises:
            AuthenticationError: For all authentication-related failures:
                - 401: Invalid token, expired token, user not found
                - 503: HRM service unavailable, network errors
                - 500: Internal server errors
            ValueError: For invalid input parameters
            
        Caching Strategy:
            - Cache Key: SHA256 hash of token with "erp_auth:" prefix
            - Cache TTL: Configurable via AUTH_CACHE_TTL setting
            - Cache Hit: Returns cached result immediately
            - Cache Miss: Validates with HRM service and caches result
            
        Performance Notes:
            - Cached validations typically complete in < 1ms
            - Network validations complete in 50-200ms depending on network
            - Cache significantly reduces load on HRM service
        """
        
        # Input validation
        if not token or not isinstance(token, str):
            logger.warning("Token validation failed: Invalid token parameter")
            raise ValueError("Token must be a non-empty string")
        
        if not hasattr(settings, 'HRM_AUTH_URL') or not settings.HRM_AUTH_URL:
            logger.error("HRM_AUTH_URL not configured")
            raise AuthenticationError("Authentication service not configured", 503)
        
        # Step 1: Check cache for existing validation result
        cache_key = cls._get_cache_key(token)
        cached_result = _local_auth_cache.get(cache_key)
        if cached_result:
            return dict(cached_result)

        cached_result = cache.get(cache_key)

        if cached_result:
            logger.debug(f"Authentication cache hit for user: {cached_result.get('username', 'unknown')}")
            _local_auth_cache.set(cache_key, cached_result, cls._cache_ttl_for(token, LOCAL_AUTH_CACHE_TTL))
            return dict(cached_result)
        
        logger.debug("Authentication cache miss, validating with HRM service")
        
        # Step 2: Prepare request to HRM service
        try:
            # Generate current timestamp for request
            timestamp = str(time.time())
            
            # Prepare request body
            request_data = {"token": token}
            body = json.dumps(request_data)
            
            # Generate HMAC signature for service authentication
            signature = cls._generate_signature(
                settings.SERVICE_NAME,
                timestamp,
                body
            )
            
            # Prepare request headers
            headers = {
                'Content-Type': 'application/json',
                'X-Service-Name': settings.SERVICE_NAME,
                'X-Service-Signature': signature,
                'X-Timestamp': timestamp,
                'User-Agent': f'{settings.SERVICE_NAME}-AuthClient/1.0'
            }
            
        except Exception as e:
            logger.error(f"Failed to prepare authentication request: {str(e)}")
            raise AuthenticationError("Request preparation failed", 500)
        
        # Step 3: Send request to HRM service with error handling
        try:
            # Configure request timeout
            timeout = getattr(settings, 'AUTH_REQUEST_TIMEOUT', 10)
            
            logger.debug(f"Sending token validation request to HRM service: {settings.HRM_AUTH_URL}")
            
            # Send POST request to HRM service
            response = get_session().post(
                settings.HRM_AUTH_URL,
                headers=headers,
                data=body,
                timeout=timeout,
                verify=True  # Always verify SSL certificates in production
            )
            
            logger.debug(f"Received response from HRM service: {response.status_code}")
            
        except requests.exceptions.Timeout:
            logger.error(f"HRM service request timeout after {timeout}s")
            raise AuthenticationError("Authentication service timeout", 503)
            
        except requests.exceptions.ConnectionError as e:
            logger.error(f"HRM service connection error: {str(e)}")
            raise AuthenticationError("Authentication service unavailable", 503)
            
        except requests.exceptions.RequestException as e:
            logger.error(f"HRM service request error: {str(e)}")
            raise AuthenticationError("Authentication service error", 503)
        
        # Step 4: Process response from HRM service
        try:
            # Handle successful response (200 OK)
            if response.status_code == 200:
                try:
                    result = response.json()
                except json.JSONDecodeError:
                    logger.error("Invalid JSON response from HRM service")
                    raise AuthenticationError("Authentication service returned invalid response", 503)
                
                # Validate response structure
                if not isinstance(result, dict):
                    logger.error("HRM service returned non-dict response")
                    raise AuthenticationError("Authentication service error", 503)
                
                # Check if token validation was successful
                if result.get('valid'):
                    # Validate required fields in response
                    required_fields = ['user_id', 'username']
                    missing_fields = [field for field in required_fields if field not in result]
                    
                    if missing_fields:
                        logger.error(f"HRM service response missing required fields: {missing_fields}")
                        raise AuthenticationError("Authentication service returned incomplete data", 503)
                    
                    # Cache successful validation result, never past the token's own expiry
                    cache_ttl = cls._cache_ttl_for(token, getattr(settings, 'AUTH_CACHE_TTL', 300))
                    if cache_ttl > 0:
                        cache.set(cache_key, result, cache_ttl)
                        _local_auth_cache.set(cache_key, result, min(cache_ttl, LOCAL_AUTH_CACHE_TTL))
                    
                    logger.info(f"Token validated successfully for user: {result.get('username')} "
                              f"(ID: {result.get('user_id')})")
                    return result
                    
                else:
                    # Token validation failed
                    error_msg = result.get('error', 'Token validation failed')
                    logger.warning(f"Token validation failed: {error_msg}")
                    raise AuthenticationError(error_msg, 401)
            
            # Handle authentication errors (401 Unauthorized)
            elif response.status_code == 401:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('error', 'Authentication failed')
                except json.JSONDecodeError:
                    error_msg = 'Authentication failed'
                
                logger.warning(f"Authentication failed: {error_msg}")
                raise AuthenticationError(error_msg, 401)
            
            # Handle service errors (4xx, 5xx)
            else:
                logger.error(f"HRM service error: {response.status_code} - {response.text[:200]}")
                raise AuthenticationError("Authentication service error", 503)
                
        except AuthenticationError:
            # Re-raise AuthenticationError as-is
            raise
            
        except Exception as e:
            # Handle unexpected errors
            logger.error(f"Unexpected error processing HRM service response: {str(e)}", exc_info=True)
            raise AuthenticationError("Authentication processing error", 503)