"""
Service Communication - Lightweight Client for Satellite Services (ERP, Inventory, etc.)

This is a SINGLE FILE solution for services that need to communicate with HRM (mother service).
NO database models needed - just add this file and configure settings.py

Settings.py:
------------
SERVICE_NAME = 'erp'
ALLOWED_SERVICES = ['hrm']

SERVICES = {
    'hrm': {
        'url': 'https://hrm.company.com',  # or http://localhost:8001 for dev
    },
}

Environment Variables:
----------------------
SERVICE_SECRET_ERP_TO_HRM=your-shared-secret
SERVICE_SECRET_HRM_TO_ERP=your-shared-secret
"""

import os
import hmac
import hashlib
import time
import json
import logging
import requests
from typing import Any, Dict, Optional, Callable, List
from functools import wraps
from django.conf import settings
from django.utils import timezone
from rest_framework import authentication, exceptions
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

logger = logging.getLogger(__name__)


# ============================================================================
# EXCEPTIONS
# ============================================================================

class ServiceError(Exception):
    def __init__(self, message: str, status_code: int = None):
        self.message = message
        self.status_code = status_code
        super().__init__(message)


# ============================================================================
# SERVICE CLIENT - For making requests TO other services
# ============================================================================

class ServiceClient:
    """
    Make authenticated requests to other services
    
    Usage:
        client = ServiceClient('hrm')
        employees = client.get('/api/employees/')
        result = client.post('/api/orders/', data={'item': 'test'})
    """
    
    def __init__(self, target_service: str, timeout: int = 10):
        self.target = target_service
        self.source = settings.SERVICE_NAME
        self.timeout = timeout
        
        # Get config
        services = getattr(settings, 'SERVICES', {})
        if target_service not in services:
            raise ValueError(f"Service '{target_service}' not in settings.SERVICES")
        self.base_url = services[target_service]['url'].rstrip('/')
        
        # Get secret
        env_var = f"SERVICE_SECRET_{self.source.upper()}_TO_{target_service.upper()}"
        self.secret = os.environ.get(env_var)
        if not self.secret:
            raise ValueError(f"Set environment variable: {env_var}")
    
    def _sign(self, timestamp: str, body: str) -> str:
        message = f"{self.source}:{timestamp}:{body}"
        return hmac.new(self.secret.encode(), message.encode(), hashlib.sha256).hexdigest()
    
    def request(self, method: str, endpoint: str, data: Any = None, 
                params: dict = None, user_token: str = None) -> dict:
        url = f"{self.base_url}{endpoint}"
        body = json.dumps(data) if data else ''
        timestamp = str(int(time.time()))
        
        headers = {
            'Content-Type': 'application/json',
            'X-Service-Name': self.source,
            'X-Service-Signature': self._sign(timestamp, body),
            'X-Timestamp': timestamp,
        }
        if user_token:
            headers['Authorization'] = f'Bearer {user_token}'
        
        try:
            resp = requests.request(method, url, headers=headers, 
                                   data=body or None, params=params, timeout=self.timeout)
            if not resp.ok:
                raise ServiceError(resp.text, resp.status_code)
            return resp.json() if resp.text else {}
        except requests.RequestException as e:
            raise ServiceError(f"Service unavailable: {e}", 503)
    
    def get(self, endpoint: str, **kw): return self.request('GET', endpoint, **kw)
    def post(self, endpoint: str, data=None, **kw): return self.request('POST', endpoint, data=data, **kw)
    def put(self, endpoint: str, data=None, **kw): return self.request('PUT', endpoint, data=data, **kw)
    def delete(self, endpoint: str, **kw): return self.request('DELETE', endpoint, **kw)


# ============================================================================
# SERVICE AUTHENTICATION - For validating requests FROM other services
# ============================================================================

class ServiceUser:
    """Pseudo-user for service-authenticated requests"""
    def __init__(self, service_name: str):
        self.service_name = service_name
        self.is_authenticated = True
        self.is_anonymous = False
        self.username = f"service:{service_name}"
        self.pk = None
    
    def has_perm(self, perm): return True


class ServiceAuthentication(authentication.BaseAuthentication):
    """
    DRF authentication for incoming service requests
    
    Usage:
        class MySyncView(APIView):
            authentication_classes = [ServiceAuthentication]
            permission_classes = []
    """
    
    def authenticate(self, request):
        service_name = request.META.get('HTTP_X_SERVICE_NAME')
        if not service_name:
            return None  # Not a service request
        
        signature = request.META.get('HTTP_X_SERVICE_SIGNATURE')
        timestamp = request.META.get('HTTP_X_TIMESTAMP')
        
        if not signature or not timestamp:
            raise exceptions.AuthenticationFailed("Missing auth headers")
        
        # Check allowed
        allowed = getattr(settings, 'ALLOWED_SERVICES', [])
        if service_name not in allowed:
            raise exceptions.AuthenticationFailed(f"Service '{service_name}' not allowed")
        
        # Check timestamp (5 min tolerance)
        try:
            if abs(time.time() - float(timestamp)) > 300:
                raise exceptions.AuthenticationFailed("Request expired")
        except ValueError:
            raise exceptions.AuthenticationFailed("Invalid timestamp")
        
        # Verify signature
        env_var = f"SERVICE_SECRET_{service_name.upper()}_TO_{settings.SERVICE_NAME.upper()}"
        secret = os.environ.get(env_var)
        if not secret:
            raise exceptions.AuthenticationFailed("Secret not configured")
        
        body = request.body.decode('utf-8') if request.body else ''
        expected = hmac.new(secret.encode(), f"{service_name}:{timestamp}:{body}".encode(), 
                          hashlib.sha256).hexdigest()
        
        if not hmac.compare_digest(signature, expected):
            raise exceptions.AuthenticationFailed("Invalid signature")
        
        request.service_name = service_name
        return (ServiceUser(service_name), 'service')


# ============================================================================
# WEBHOOK SENDER - For pushing notifications TO other services
# ============================================================================

class WebhookSender:
    """
    Send webhooks to other services
    
    Usage:
        WebhookSender.send('hrm', 'order.created', {'order_id': '123'})
    """
    
    @classmethod
    def send(cls, target_service: str, event_type: str, data: dict, 
             endpoint: str = '/api/webhook/', async_send: bool = False) -> bool:
        
        payload = {
            'event_type': event_type,
            'timestamp': timezone.now().isoformat(),
            'source_service': settings.SERVICE_NAME,
            'data': data
        }
        
        if async_send:
            import threading
            threading.Thread(target=cls._send, args=(target_service, endpoint, payload), daemon=True).start()
            return True
        return cls._send(target_service, endpoint, payload)
    
    @classmethod
    def _send(cls, target: str, endpoint: str, payload: dict) -> bool:
        try:
            client = ServiceClient(target)
            client.post(endpoint, data=payload)
            logger.info(f"Webhook sent: {payload['event_type']} -> {target}")
            return True
        except Exception as e:
            logger.error(f"Webhook failed: {payload['event_type']} -> {target}: {e}")
            return False


# ============================================================================
# WEBHOOK RECEIVER - For receiving notifications FROM other services
# ============================================================================

_handlers: Dict[str, List[Callable]] = {}

def webhook_handler(event_type: str):
    """
    Register a webhook handler
    
    Usage:
        @webhook_handler('employee.created')
        def handle_employee(data, source_service):
            print(f"Got employee from {source_service}: {data}")
    """
    def decorator(func):
        _handlers.setdefault(event_type, []).append(func)
        return func
    return decorator


class WebhookReceiver(APIView):
    """
    Receive webhooks from other services
    
    Usage:
        # urls.py
        path('api/webhook/', WebhookReceiver.as_view()),
    """
    authentication_classes = [ServiceAuthentication]
    permission_classes = []
    
    def post(self, request):
        event_type = request.data.get('event_type')
        data = request.data.get('data', {})
        source = getattr(request, 'service_name', 'unknown')
        
        handlers = _handlers.get(event_type, [])
        if not handlers:
            return Response({'status': 'no_handler', 'event': event_type})
        
        for handler in handlers:
            try:
                handler(data, source)
            except Exception as e:
                logger.error(f"Handler error {handler.__name__}: {e}")
        
        return Response({'status': 'ok', 'handlers': len(handlers)})