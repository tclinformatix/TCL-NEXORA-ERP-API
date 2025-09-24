import logging
import time
import json
from django.utils.deprecation import MiddlewareMixin
from django.http import JsonResponse

# Get loggers
request_logger = logging.getLogger('erp.requests')
error_logger = logging.getLogger('erp.errors')
auth_logger = logging.getLogger('erp.auth')

class ERPLoggerMiddleware(MiddlewareMixin):
    """
    Automatic logging middleware for ERP system
    Logs all requests, responses, and errors without manual implementation
    """
    def process_request(self, request):
        """Log incoming requests"""
        request.start_time = time.time()
        
        # Log request info
        request_logger.info(f"REQUEST: {request.method} {request.path}", extra={
            'method': request.method,
            'path': request.path,
            'user': getattr(request.user, 'username', 'anonymous'),
            'ip': self.get_client_ip(request),
            'user_agent': request.META.get('HTTP_USER_AGENT', ''),
        })
        
        return None
    
    def process_response(self, request, response):
        """Log responses"""
        # Calculate response time
        if hasattr(request, 'start_time'):
            response_time = time.time() - request.start_time
        else:
            response_time = 0
        
        # Determine log level based on status code
        status_code = response.status_code
        if status_code >= 500:
            log_level = logging.ERROR
        elif status_code >= 400:
            log_level = logging.WARNING
        else:
            log_level = logging.INFO
        
        # Log response
        request_logger.log(log_level, f"RESPONSE: {request.method} {request.path} - {status_code}", extra={
            'method': request.method,
            'path': request.path,
            'status_code': status_code,
            'response_time': round(response_time, 3),
            'user': getattr(request.user, 'username', 'anonymous'),
            'ip': self.get_client_ip(request),
        })
        
        return response
    
    def process_exception(self, request, exception):
        """Log exceptions"""
        error_logger.error(f"EXCEPTION: {request.method} {request.path} - {str(exception)}", extra={
            'method': request.method,
            'path': request.path,
            'exception_type': exception.__class__.__name__,
            'exception_message': str(exception),
            'user': getattr(request.user, 'username', 'anonymous'),
            'ip': self.get_client_ip(request),
        }, exc_info=True)
        
        # Return JSON error response for API endpoints
        if request.path.startswith('/api/'):
            return JsonResponse({
                'error': 'Internal server error',
                'code': 'INTERNAL_ERROR'
            }, status=500)
        
        return None
    
    def get_client_ip(self, request):
        """Get client IP address"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip

class AuthenticationLoggingMixin:
    """
    Mixin to add to authentication middleware for auth-specific logging
    Add this to your existing HRMAuthenticationMiddleware
    """
    
    def log_auth_success(self, request, username):
        """Log successful authentication"""
        auth_logger.info(f"AUTH SUCCESS: {username}", extra={
            'username': username,
            'ip': self.get_client_ip(request),
            'path': request.path,
            'method': request.method,
        })
    
    def log_auth_failure(self, request, reason):
        """Log authentication failure"""
        auth_logger.warning(f"AUTH FAILED: {reason}", extra={
            'reason': reason,
            'ip': self.get_client_ip(request),
            'path': request.path,
            'method': request.method,
        })
    
    def get_client_ip(self, request):
        """Get client IP address"""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
    