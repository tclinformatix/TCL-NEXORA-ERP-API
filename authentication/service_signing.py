"""
HMAC signing for HRM <-> ERP service calls. HRM keeps a byte-identical copy in
``authentication/utils/service_signing.py``; edit both together.

v1 signed ``service:timestamp:body``. Nothing in it was unique to one request, so a
captured request could be replayed for the whole 5-minute window, and a captured GET
(empty body) could be replayed against any other GET with any query string.

v2 adds a random nonce, the HTTP method and the query parameters. The receiver stores
each nonce until the window closes, so a request is accepted once. v2 travels in its
own headers next to the v1 signature, so a receiver that only knows v1 keeps working
through a rolling deploy.

While ``SERVICE_AUTH_ACCEPT_LEGACY`` is True (the default) a request whose v1
signature is valid is accepted even if its v2 part does not verify; the mismatch is
logged so it can be fixed before the flag is turned off. With the flag off, v2 is
required.
"""

import hashlib
import hmac
import logging
import secrets
import time
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

SERVICE_HEADER = 'X-Service-Name'
TIMESTAMP_HEADER = 'X-Timestamp'
LEGACY_SIGNATURE_HEADER = 'X-Service-Signature'
V2_SIGNATURE_HEADER = 'X-Service-Signature-V2'
NONCE_HEADER = 'X-Service-Nonce'

DEFAULT_WINDOW_SECONDS = 300
MAX_NONCE_LENGTH = 64


class ServiceSignatureError(Exception):
    """The request is not a correctly signed call from an allowed service."""


def _as_text(body):
    if body is None:
        return ''
    if isinstance(body, bytes):
        return body.decode('utf-8')
    return body


def _hmac(secret, message):
    return hmac.new(secret.encode('utf-8'), message.encode('utf-8'), hashlib.sha256).hexdigest()


def canonical_query(params):
    """
    Query parameters as one sorted, url-encoded string.

    Accepts what a caller hands to ``requests`` (a dict, possibly with list values or
    None values, which requests drops) or what Django parsed (a QueryDict), and gives
    the same string for both.
    """
    if not params:
        return ''
    if hasattr(params, 'lists'):
        items = [(key, value) for key, values in params.lists() for value in values]
    elif isinstance(params, dict):
        items = []
        for key, value in params.items():
            if value is None:
                continue
            if isinstance(value, (list, tuple)):
                items.extend((key, v) for v in value if v is not None)
            else:
                items.append((key, value))
    else:
        items = list(params)
    return urlencode(sorted((str(key), str(value)) for key, value in items))


def legacy_signature(secret, service_name, timestamp, body):
    return _hmac(secret, f"{service_name}:{timestamp}:{_as_text(body)}")


def v2_signature(secret, service_name, timestamp, nonce, method, query, body):
    body_hash = hashlib.sha256(_as_text(body).encode('utf-8')).hexdigest()
    message = '\n'.join(['v2', service_name, str(timestamp), nonce, method.upper(), query, body_hash])
    return _hmac(secret, message)


def sign_headers(service_name, secret, body='', method='POST', params=None, timestamp=None):
    """Headers for an outgoing service call, carrying both the v1 and the v2 signature."""
    timestamp = str(timestamp if timestamp is not None else int(time.time()))
    nonce = secrets.token_hex(16)
    return {
        SERVICE_HEADER: service_name,
        TIMESTAMP_HEADER: timestamp,
        LEGACY_SIGNATURE_HEADER: legacy_signature(secret, service_name, timestamp, body),
        NONCE_HEADER: nonce,
        V2_SIGNATURE_HEADER: v2_signature(
            secret, service_name, timestamp, nonce, method, canonical_query(params), body,
        ),
    }


def accept_legacy():
    return getattr(settings, 'SERVICE_AUTH_ACCEPT_LEGACY', True)


def _claim_nonce(service_name, nonce, window):
    """True the first time a nonce is seen inside the window."""
    try:
        return cache.add(f"svc_nonce:{service_name}:{nonce}", 1, timeout=window * 2)
    except Exception:
        # The signature is still verified; only replay detection is lost while the
        # cache is down, which is better than refusing every service call.
        logger.warning("Service nonce cache unavailable; replay check skipped", exc_info=True)
        return True


def verify_request(request, secret=None, allowed_services=None, window=None):
    """
    Return the calling service's name, or raise ServiceSignatureError.

    ``request`` may be a Django HttpRequest or a DRF Request.
    """
    headers = request.headers
    service_name = headers.get(SERVICE_HEADER)
    timestamp = headers.get(TIMESTAMP_HEADER)
    legacy = headers.get(LEGACY_SIGNATURE_HEADER)
    signature_v2 = headers.get(V2_SIGNATURE_HEADER)
    nonce = headers.get(NONCE_HEADER)

    if not service_name or not timestamp or not (legacy or signature_v2):
        raise ServiceSignatureError('Missing service authentication headers')

    if allowed_services is None:
        allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
    if service_name not in allowed_services:
        logger.warning("Service auth refused: service %r is not allowed", service_name)
        raise ServiceSignatureError('Unauthorized service')

    window = window or getattr(settings, 'SERVICE_AUTH_TIMESTAMP_WINDOW', DEFAULT_WINDOW_SECONDS)
    try:
        age = abs(time.time() - float(timestamp))
    except (TypeError, ValueError):
        raise ServiceSignatureError('Invalid timestamp')
    if age > window:
        raise ServiceSignatureError('Request expired')

    secret = secret if secret is not None else getattr(settings, 'SERVICE_AUTH_SECRET', '')
    if not secret:
        logger.error("SERVICE_AUTH_SECRET is not configured")
        raise ServiceSignatureError('Service configuration error')

    try:
        body = _as_text(request.body)
    except UnicodeDecodeError:
        raise ServiceSignatureError('Invalid request body')

    v2_ok = False
    if signature_v2 and nonce and len(nonce) <= MAX_NONCE_LENGTH:
        expected = v2_signature(
            secret, service_name, timestamp, nonce, request.method,
            canonical_query(request.GET), body,
        )
        v2_ok = hmac.compare_digest(signature_v2, expected)

    if v2_ok:
        if not _claim_nonce(service_name, nonce, window):
            logger.warning("Service auth refused: replayed nonce from %s", service_name)
            raise ServiceSignatureError('Replayed request')
        return service_name

    if not accept_legacy():
        logger.warning("Service auth refused: no valid v2 signature from %s", service_name)
        raise ServiceSignatureError('Invalid signature')

    if not legacy or not hmac.compare_digest(
        legacy, legacy_signature(secret, service_name, timestamp, body)
    ):
        logger.warning("Service auth refused: invalid signature from %s", service_name)
        raise ServiceSignatureError('Invalid signature')

    if signature_v2:
        logger.warning(
            "Service call from %s passed v1 but not v2 (%s %s); fix before turning "
            "SERVICE_AUTH_ACCEPT_LEGACY off", service_name, request.method, request.path,
        )
    return service_name
