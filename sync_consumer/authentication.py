import logging
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from authentication.service_signing import ServiceSignatureError, verify_request

logger = logging.getLogger(__name__)

class ServiceAuthentication(BaseAuthentication):
    """
    Service-to-service authentication for webhook receiver
    Uses the same authentication pattern as the HRM system
    """
    
    def authenticate(self, request):
        """
        Authenticate incoming webhook request from HRM
        
        Validates:
        1. Required headers presence
        2. Timestamp (within 5 minutes)
        3. Service whitelist
        4. HMAC signature
        
        Args:
            request: Django request object
            
        Returns:
            tuple: (None, SERVICE_AUTH) if valid
            
        Raises:
            AuthenticationFailed: If validation fails
        """
        try:
            service_name = verify_request(request)
        except ServiceSignatureError as e:
            logger.warning("Webhook auth failed: %s", e)
            raise AuthenticationFailed(str(e))

        logger.debug(f"Webhook auth successful from service: {service_name}")
        request.service_name = service_name
        # No user object for a service; request.auth marks the request as one.
        return (None, SERVICE_AUTH)


# request.auth for a request authenticated by ServiceAuthentication.
SERVICE_AUTH = 'service'


class IsVerifiedService(BasePermission):
    """Only a request that passed ServiceAuthentication."""

    def has_permission(self, request, view):
        return getattr(request, 'auth', None) == SERVICE_AUTH
