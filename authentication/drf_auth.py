"""
DRF Authentication Class for HRM JWT System

This module provides a Django REST Framework compatible authentication class
that integrates with your existing HRM JWT authentication system.

It replaces rest_framework_simplejwt.authentication.JWTAuthentication
with your custom HRM token validation.
"""

from rest_framework import authentication, exceptions
from authentication.client import HRMAuthClient, AuthenticationError
from authentication.models import ERPUser
from authentication.session_context import set_current_sid
import logging

logger = logging.getLogger(__name__)


class HRMJWTAuthentication(authentication.BaseAuthentication):
    """
    Custom DRF authentication class for HRM JWT tokens
    
    This class integrates your HRM authentication system with DRF's
    authentication framework, replacing SimpleJWT.
    
    Usage in settings.py:
        REST_FRAMEWORK = {
            'DEFAULT_AUTHENTICATION_CLASSES': (
                'authentication.authentication.HRMJWTAuthentication',
                'rest_framework.authentication.SessionAuthentication',  # For Django admin
            ),
        }
    
    How it works:
    1. Extract token from Authorization header
    2. Validate with HRM service (using your existing HRMAuthClient)
    3. Create ERPUser instance from validation response
    4. Return (user, token) tuple to DRF
    
    Benefits:
    - Works seamlessly with DRF ViewSets and permissions
    - Reuses your existing HRM token validation logic
    - Maintains caching and error handling from HRMAuthClient
    - Compatible with browsable API
    """
    
    keyword = 'Bearer'
    
    def authenticate(self, request):
        """
        Authenticate request using HRM JWT token
        
        Args:
            request: DRF Request object
            
        Returns:
            tuple: (user, token) if authentication successful
            None: If no authentication attempted (allows other auth classes)
            
        Raises:
            AuthenticationFailed: If authentication fails
        """
        # Get Authorization header
        auth_header = self.get_authorization_header(request)
        
        if not auth_header:
            # No token provided - let other auth methods try
            return None
        
        # Extract token from header
        token = self.extract_token(auth_header)
        
        if not token:
            # Invalid header format
            return None
        
        # HRMAuthenticationMiddleware already validated this same header for this
        # request; validating again only repeated the cache round trip (or, on a
        # miss, the HTTP call to HRM).
        django_request = getattr(request, '_request', request)
        if (getattr(django_request, 'auth_method', None) == 'hrm_jwt'
                and isinstance(getattr(django_request, 'user', None), ERPUser)):
            return (django_request.user, token)

        # Validate token with HRM service
        try:
            user_data = HRMAuthClient.validate_token(token)
            
            # Create ERPUser instance from validated data
            user = ERPUser(user_data)
            set_current_sid(user_data.get('sid'))
            
            logger.debug(f"DRF authentication successful for user: {user.username}")
            
            # Return (user, auth) tuple
            # 'auth' is the token, stored for potential later use
            return (user, token)
            
        except AuthenticationError as e:
            # HRM validation failed
            logger.warning(f"DRF authentication failed: {e.message}", extra={
                'event_type': 'drf_auth_failed',
                'error': e.message,
                'status_code': e.status_code,
                'ip': request.META.get('REMOTE_ADDR', 'unknown')
            })
            
            # Raise DRF's AuthenticationFailed exception
            raise exceptions.AuthenticationFailed(e.message)
            
        except Exception as e:
            # Unexpected error
            logger.error(f"DRF authentication error: {str(e)}", exc_info=True)
            raise exceptions.AuthenticationFailed("Authentication service error")
    
    def get_authorization_header(self, request):
        """
        Extract Authorization header from request
        
        Args:
            request: DRF Request object
            
        Returns:
            str: Authorization header value or empty string
        """
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')
        return auth_header
    
    def extract_token(self, auth_header):
        """
        Extract token from Authorization header
        
        Expected format: "Bearer <token>"
        
        Args:
            auth_header (str): Authorization header value
            
        Returns:
            str or None: Token if valid format, None otherwise
        """
        if not auth_header:
            return None
        
        parts = auth_header.split()
        
        # Check format: "Bearer <token>"
        if len(parts) != 2:
            return None
        
        if parts[0].lower() != self.keyword.lower():
            return None
        
        return parts[1]
    
    def authenticate_header(self, request):
        """
        Return WWW-Authenticate header for 401 responses
        
        This is called by DRF when authentication fails and it needs
        to return a 401 response with proper headers.
        
        Returns:
            str: WWW-Authenticate header value
        """
        return f'{self.keyword} realm="api"'


class MultiAuthSupport(authentication.BaseAuthentication):
    """
    Wrapper authentication class that tries multiple authentication methods
    
    This allows supporting both:
    1. HRM JWT authentication (for API clients)
    2. Django session authentication (for browsable API / admin)
    
    Usage in settings.py:
        REST_FRAMEWORK = {
            'DEFAULT_AUTHENTICATION_CLASSES': (
                'authentication.authentication.MultiAuthSupport',
            ),
        }
    """
    
    def __init__(self):
        self.auth_classes = [
            HRMJWTAuthentication(),
            authentication.SessionAuthentication(),
        ]
    
    def authenticate(self, request):
        """
        Try each authentication method in order
        
        Returns first successful authentication or None
        """
        for auth_class in self.auth_classes:
            try:
                result = auth_class.authenticate(request)
                if result is not None:
                    # Authentication successful
                    user, auth = result
                    logger.debug(f"Authenticated via {auth_class.__class__.__name__}")
                    return (user, auth)
            except exceptions.AuthenticationFailed:
                # This auth method failed, try next
                continue
        
        # No authentication succeeded
        return None
    
    def authenticate_header(self, request):
        """
        Return authenticate header from first auth class
        """
        return self.auth_classes[0].authenticate_header(request)