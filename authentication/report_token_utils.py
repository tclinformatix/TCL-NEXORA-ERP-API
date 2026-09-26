"""
Report tokens: links inside exported reports that open further exports.

A token stands in for the caller's JWT so the JWT itself is not written into
the document. It used to be accepted on any path and any method, which made a
link found in a shared PDF a full login for an hour. Now it only works for GET
requests under the report path it was issued for, and it is still refused once
the underlying login ends (expiry, logout, block — HRM validates the JWT).
"""

import uuid

from django.core.cache import cache

REPORT_TOKEN_TTL = 3600  # 1 hour
CACHE_PREFIX = "report_token:"
DEFAULT_PATH_PREFIX = '/api/accounting/report/'


def create_report_token(jwt_token: str, path_prefix: str = DEFAULT_PATH_PREFIX) -> str:
    """Store a JWT, usable only under ``path_prefix``, and return its key."""
    token_id = str(uuid.uuid4())
    cache.set(
        f"{CACHE_PREFIX}{token_id}",
        {'jwt': jwt_token, 'path_prefix': path_prefix},
        timeout=REPORT_TOKEN_TTL,
    )
    return token_id


def resolve_report_token(token_id: str, request=None) -> str | None:
    """
    The JWT behind ``token_id`` if it may be used for ``request``; otherwise None.

    Entries written before scoping existed (a bare JWT string) get the default
    report prefix.
    """
    stored = cache.get(f"{CACHE_PREFIX}{token_id}")
    if not stored:
        return None
    if isinstance(stored, str):
        stored = {'jwt': stored, 'path_prefix': DEFAULT_PATH_PREFIX}
    if request is not None:
        if request.method != 'GET':
            return None
        if not request.path.startswith(stored.get('path_prefix') or DEFAULT_PATH_PREFIX):
            return None
    return stored.get('jwt')
