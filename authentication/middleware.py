"""
ERP Authentication Middleware

This module provides Django middleware for automatically authenticating requests
using JWT tokens validated through the HRM service. It implements transparent
authentication where users are automatically logged in based on valid JWT tokens.

Key Features:
- Automatic JWT token extraction from Authorization headers
- Transparent authentication with HRM service validation
- Comprehensive logging for security auditing
- Configurable path-based authentication skipping
- Detailed error handling and reporting
- IP address tracking for security monitoring

Authentication Flow:
1. Extract JWT token from Authorization header
2. Skip authentication for configured paths
3. Validate token with HRM service (with caching)
4. Create ERPUser instance from validated data
5. Attach user to request object
6. Log all authentication events for auditing

Security Features:
- Request path filtering for public endpoints
- Automatic token extraction and validation
- Comprehensive audit logging
- Error isolation to prevent information leakage
- Client IP tracking for security monitoring

"""

import logging
from django.utils.deprecation import MiddlewareMixin
from django.contrib.auth.models import AnonymousUser
from django.http import JsonResponse
from .client import HRMAuthClient, AuthenticationError
from .models import ERPUser
from .report_token_utils import resolve_report_token
from .session_context import reset_current_sid, set_current_sid

# Configure loggers for different types of events
logger = logging.getLogger(__name__)
auth_logger = logging.getLogger('erp.auth')


class HRMAuthenticationMiddleware(MiddlewareMixin):
    """
    Middleware for automatic JWT token authentication using HRM service
    
    This middleware processes all incoming requests to authenticate users
    based on JWT tokens in the Authorization header. It provides transparent
    authentication without requiring explicit login calls.
    
    Process Flow:
    1. Check if request path should skip authentication
    2. Extract JWT token from Authorization header
    3. Validate token with HRM service (cached for performance)
    4. Create ERPUser instance from response data
    5. Attach authenticated user to request object
    6. Log authentication events for security auditing
    
    Configuration:
        SKIP_PATHS: List of URL prefixes that bypass authentication
        Default skip paths include: /admin/, /health/, /static/, /media/
    
    Request Object Modifications:
        - request.user: ERPUser instance (authenticated) or AnonymousUser
        - request.auth_method: String indicating authentication method ('hrm_jwt')
        - request.auth_error: AuthenticationError instance if auth failed
    
    Logging:
        All authentication events are logged to 'erp.auth' logger with
        structured data including user info, IP addresses, and request details.
    """
    
    # URL prefixes that should skip authentication
    # These paths are typically used for:
    # - Admin interface (/admin/)
    # - Health checks (/health/)
    # - Static files (/static/, /media/)
    # - Favicon requests (/favicon.ico)
    SKIP_PATHS = [
        '/admin/',      # Django admin interface
        '/health/',     # Health check endpoints
        '/static/',     # Static file serving
        '/media/',      # Media file serving
        '/favicon.ico', # Browser favicon requests
        '/robots.txt',  # Search engine robots file
        '/api/docs/',   # API documentation (if using DRF)
    ]
    
    def process_request(self, request):
        """
        Process incoming request for JWT token authentication
        
        This method is called for every incoming request before the view
        is executed. It handles the complete authentication process including
        token extraction, validation, user creation, and error handling.
        
        Args:
            request (HttpRequest): Django HTTP request object
                Will be modified to include:
                - request.user: Authenticated user or AnonymousUser
                - request.auth_method: Authentication method used
                - request.auth_error: Error details if authentication failed
        
        Returns:
            None: Authentication successful, continue to view
            HttpResponse: Early response for certain error conditions
        
        Side Effects:
            - Modifies request.user attribute
            - Logs authentication events
            - Caches validation results
            - Records authentication errors
        
        Error Handling:
            Authentication errors are handled gracefully:
            - Missing tokens: User set to AnonymousUser, request continues
            - Invalid tokens: User set to AnonymousUser, error logged
            - Service errors: User set to AnonymousUser, error logged
        """
        
        # Step 1: Check if authentication should be skipped for this path
        if self._should_skip_auth(request.path):
            logger.debug(f"Skipping authentication for path: {request.path}")
            return None
        
        if hasattr(request, 'user') and request.user.is_authenticated:
            logger.debug(f"User already authenticated via session: {request.user.username}")
            return None
        
        # Step 2: Extract JWT token from Authorization header
        token = self._extract_token(request)

        # If a report_token was present but resolved to nothing, it has expired.
        # JSON (not HTML) so a PDF-preview proxy/viewer that only inspects
        # Content-Type before rendering never mistakes this for report bytes.
        if not token and request.GET.get('report_token'):
            return JsonResponse({
                'error': 'This report link has expired. Please regenerate the report.',
                'code': 'REPORT_LINK_EXPIRED'
            }, status=410)

        if not token:
            # No token provided - set anonymous user and log
            request.user = AnonymousUser()
            
            auth_logger.debug("Authentication skipped - no token provided", extra={
                'event_type': 'auth_no_token',
                'path': request.path,
                'method': request.method,
                'ip': self._get_client_ip(request),
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200]
            })
            
            return None
        
        # Step 3: Validate token with HRM service
        try:
            # Call HRM service to validate token (with caching)
            user_data = HRMAuthClient.validate_token(token)
            
            # Create ERPUser instance from validated data
            request.user = ERPUser(user_data)
            request.auth_method = 'hrm_jwt'
            # Permission caches are keyed per login (session_context).
            request._erp_sid_token = set_current_sid(user_data.get('sid'))
            
            # Log successful authentication
            auth_logger.debug("Authentication successful", extra={
                'event_type': 'auth_success',
                'username': request.user.username,
                'user_id': request.user.id,
                'employee_id': request.user.employee_id,
                'ip': self._get_client_ip(request),
                'path': request.path,
                'method': request.method,
                'auth_method': 'hrm_jwt',
                'is_admin': request.user.is_admin,
                'is_staff': request.user.is_staff,
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200]
            })
            
            logger.debug(f"User authenticated successfully: {request.user.username} "
                        f"(ID: {request.user.id}) from IP: {self._get_client_ip(request)}")
            
        except AuthenticationError as e:
            # Handle authentication errors (invalid token, expired, etc.)
            request.user = AnonymousUser()
            request.auth_error = e
            
            # Log authentication failure with detailed information
            auth_logger.warning("Authentication failed", extra={
                'event_type': 'auth_failed',
                'reason': e.message,
                'status_code': e.status_code,
                'ip': self._get_client_ip(request),
                'path': request.path,
                'method': request.method,
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200]
            })
            
            logger.debug(f"Authentication failed: {e.message} "
                        f"from IP: {self._get_client_ip(request)}")
        
        except Exception as e:
            # Handle unexpected errors during authentication
            request.user = AnonymousUser()
            request.auth_error = AuthenticationError("Authentication service error")
            
            # Log unexpected errors with full traceback
            auth_logger.error("Authentication error - unexpected exception", extra={
                'event_type': 'auth_error',
                'error_type': e.__class__.__name__,
                'error_message': str(e),
                'ip': self._get_client_ip(request),
                'path': request.path,
                'method': request.method,
                'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200]
            }, exc_info=True)
            
            logger.error(f"Unexpected authentication error: {str(e)} "
                        f"from IP: {self._get_client_ip(request)}", exc_info=True)
        
        # Always return None to continue request processing
        return None
    
    def _should_skip_auth(self, path):
        """
        Check if the given path should skip authentication
        
        This method determines whether authentication should be bypassed
        for a specific URL path. Paths in SKIP_PATHS are intended for:
        - Public endpoints that don't require authentication
        - Administrative interfaces with separate authentication
        - Static resources that should be publicly accessible
        
        Args:
            path (str): Request path to check (e.g., '/api/orders/', '/static/css/')
        
        Returns:
            bool: True if authentication should be skipped, False otherwise
        
        Matching Logic:
            Uses prefix matching, so '/static/' matches:
            - '/static/css/app.css'
            - '/static/js/main.js'
            - '/static/images/logo.png'
        
        Performance:
            This method is called for every request, so it uses efficient
            string operations for path matching.
        """
        # Check if path starts with any of the skip path prefixes
        return any(path.startswith(skip_path) for skip_path in self.SKIP_PATHS)
    
    def _extract_token(self, request):
        """
        Extract JWT token from Authorization header
        
        This method extracts JWT tokens from the standard HTTP Authorization
        header using the Bearer token format: "Authorization: Bearer <token>"
        
        Args:
            request (HttpRequest): Django HTTP request object
        
        Returns:
            str or None: JWT token string if found, None otherwise
        
        Header Format:
            Expected format: "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."
            - Must start with "Bearer " (note the space)
            - Token follows after the "Bearer " prefix
        
        Security Notes:
            - Only extracts from Authorization header (secure)
            - Does not extract from URL parameters (prevents token leakage in logs)
            - Case-sensitive header matching for security
        """
        # Get Authorization header from request META
        auth_header = request.META.get('HTTP_AUTHORIZATION', '')

        if auth_header.startswith('Bearer '):
            token = auth_header[7:].strip()
            return token if token else None

        # Fallback for PDF export hyperlinks: resolve short-lived report token
        report_token_id = request.GET.get('report_token', '').strip()
        if report_token_id:
            return resolve_report_token(report_token_id, request)

        return None
    
    def _get_client_ip(self, request):
        """
        Get client IP address from request headers
        
        This method extracts the real client IP address, handling cases
        where the request passes through proxies, load balancers, or CDNs.
        It prioritizes X-Forwarded-For header for proxy scenarios.
        
        Args:
            request (HttpRequest): Django HTTP request object
        
        Returns:
            str: Client IP address
        
        Header Priority:
            1. X-Forwarded-For: Used by proxies and load balancers
            2. REMOTE_ADDR: Direct connection IP
        
        X-Forwarded-For Format:
            "client_ip, proxy1_ip, proxy2_ip"
            This method returns the first IP (original client)
        
        Security Notes:
            - X-Forwarded-For can be spoofed by malicious clients
            - Use with caution for security-critical decisions
            - Consider validating against trusted proxy IPs in production
        """
        # Check for X-Forwarded-For header (proxy scenario)
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        
        if x_forwarded_for:
            # X-Forwarded-For can contain multiple IPs (comma-separated)
            # First IP is the original client, others are proxy servers
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            # Direct connection - use REMOTE_ADDR
            ip = request.META.get('REMOTE_ADDR', 'unknown')
        
        return ip

    def process_response(self, request, response):
        """Forget this request's login so a reused worker thread cannot inherit it."""
        token = getattr(request, '_erp_sid_token', None)
        if token is not None:
            reset_current_sid(token)
        return response


class AuthenticationExceptionMiddleware(MiddlewareMixin):
    """
    Middleware for handling authentication exceptions globally
    
    This middleware catches AuthenticationError exceptions that may be raised
    by views or other middleware and converts them into proper HTTP responses.
    It provides consistent error formatting and logging across the application.
    
    Features:
    - Consistent error response formatting
    - Comprehensive error logging
    - Client IP tracking for security
    - Standardized error codes for API consumers
    
    Error Response Format:
        {
            "error": "Human-readable error message",
            "code": "MACHINE_READABLE_ERROR_CODE"
        }
    
    Common Error Codes:
        - AUTHENTICATION_FAILED: Token invalid, expired, or malformed
        - AUTHENTICATION_REQUIRED: No token provided
        - PERMISSION_DENIED: Valid token but insufficient permissions
        - SERVICE_UNAVAILABLE: HRM service unavailable
    """
    
    def process_exception(self, request, exception):
        """
        Handle AuthenticationError exceptions globally
        
        This method catches AuthenticationError exceptions from anywhere in
        the request processing chain and converts them into appropriate
        HTTP responses with consistent formatting and logging.
        
        Args:
            request (HttpRequest): Django HTTP request object
            exception (Exception): Exception that was raised
        
        Returns:
            JsonResponse: Formatted error response for AuthenticationError
            None: Let Django handle other exception types normally
        
        Response Format:
            HTTP 401 with JSON body:
            {
                "error": "Token expired",
                "code": "AUTHENTICATION_FAILED"
            }
        
        Logging:
            All authentication exceptions are logged with:
            - Exception details
            - Request information
            - Client IP address
            - User agent information
        """
        # Only handle AuthenticationError exceptions
        if not isinstance(exception, AuthenticationError):
            return None
        
        # Log authentication exception with detailed context
        auth_logger.error("Authentication exception occurred", extra={
            'event_type': 'auth_exception',
            'exception_message': exception.message,
            'status_code': exception.status_code,
            'path': request.path,
            'method': request.method,
            'ip': self._get_client_ip(request),
            'user_agent': request.META.get('HTTP_USER_AGENT', '')[:200],
            'user': getattr(request, 'user', None)
        })
        
        # Log for general application monitoring
        logger.warning(f"Authentication exception: {exception.message} "
                      f"for {request.method} {request.path} "
                      f"from IP: {self._get_client_ip(request)}")
        
        # Return standardized error response
        return JsonResponse({
            'error': exception.message,
            'code': 'AUTHENTICATION_FAILED'
        }, status=exception.status_code)
    
    def _get_client_ip(self, request):
        """
        Get client IP address from request headers
        
        Identical implementation to HRMAuthenticationMiddleware._get_client_ip()
        for consistency in IP address extraction across middleware classes.
        
        Args:
            request (HttpRequest): Django HTTP request object
        
        Returns:
            str: Client IP address
        """
        # Check for X-Forwarded-For header (proxy scenario)
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        
        if x_forwarded_for:
            # Take first IP from comma-separated list
            ip = x_forwarded_for.split(',')[0].strip()
        else:
            # Direct connection IP
            ip = request.META.get('REMOTE_ADDR', 'unknown')
        
        return ip