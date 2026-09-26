"""
The login (HRM ``sid``) the current request belongs to, and which logins have ended.

Permission and company/location answers cached here are keyed by the login, so
a new login never inherits what an earlier one cached, and a logout (HRM calls
``POST /api/auth/session-revoked/``) makes the old entries unreachable. A
contextvar rather than a request attribute, because the permission client is
called from utilities that never see the request.
"""

import contextvars

from django.core.cache import cache

_current_sid = contextvars.ContextVar('erp_current_sid', default='')

REVOKED_SID_KEY = 'erp_revoked_sid:{}'
# HRM's refresh-token lifetime; a revoked login cannot outlive it.
REVOKED_SID_TTL = 24 * 60 * 60


def set_current_sid(sid):
    return _current_sid.set(sid or '')


def reset_current_sid(token):
    try:
        _current_sid.reset(token)
    except (ValueError, RuntimeError):
        _current_sid.set('')


def current_sid():
    return _current_sid.get()


def revoke_sid(sid):
    if sid:
        cache.set(REVOKED_SID_KEY.format(sid), 1, REVOKED_SID_TTL)


def is_sid_revoked(sid):
    if not sid:
        return False
    try:
        return bool(cache.get(REVOKED_SID_KEY.format(sid)))
    except Exception:
        return False
