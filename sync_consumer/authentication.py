import hmac
import hashlib
import time
import logging
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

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
            tuple: (None, None) if valid
            
        Raises:
            AuthenticationFailed: If validation fails
        """
        # Extract authentication headers
        service_name = request.headers.get('X-Service-Name')
        service_signature = request.headers.get('X-Service-Signature')
        timestamp = request.headers.get('X-Timestamp')
        
        # Validate required headers
        if not all([service_name, service_signature, timestamp]):
            logger.warning("Webhook auth failed: Missing headers")
            raise AuthenticationFailed('Missing authentication headers')
        
        # Validate timestamp (prevent replay attacks)
        try:
            request_time = float(timestamp)
            current_time = time.time()
            time_diff = abs(current_time - request_time)
            
            if time_diff > 300:  # 5 minutes
                logger.warning(f"Webhook auth failed: Expired request. Time diff: {time_diff}s")
                raise AuthenticationFailed('Request expired')
        except (ValueError, TypeError):
            logger.warning("Webhook auth failed: Invalid timestamp")
            raise AuthenticationFailed('Invalid timestamp')
        
        # Verify service is whitelisted
        allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
        if service_name not in allowed_services:
            logger.warning(f"Webhook auth failed: Unauthorized service: {service_name}")
            raise AuthenticationFailed('Unauthorized service')
        
        # Validate HMAC signature
        service_secret = getattr(settings, 'SERVICE_AUTH_SECRET', '')
        
        if not service_secret:
            logger.error("SERVICE_AUTH_SECRET not configured")
            raise AuthenticationFailed('Service configuration error')
        
        try:
            request_body = request.body.decode('utf-8')
        except UnicodeDecodeError:
            logger.warning("Webhook auth failed: Invalid request body encoding")
            raise AuthenticationFailed('Invalid request body')
        
        # Generate expected signature
        message = f"{service_name}:{timestamp}:{request_body}"
        expected_signature = hmac.new(
            service_secret.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()
        
        # Constant-time comparison to prevent timing attacks
        if not hmac.compare_digest(service_signature, expected_signature):
            logger.warning(f"Webhook auth failed: Invalid signature from {service_name}")
            raise AuthenticationFailed('Invalid signature')
        
        logger.info(f"Webhook auth successful from service: {service_name}")
        return (None, None)