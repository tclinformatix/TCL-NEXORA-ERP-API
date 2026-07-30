"""
Capability probing for the UI — deliberately NOT a permission gate.

Gating is done the ordinary way, by `@require_hrm_permission` /
`@require_any_permission` sitting on each feature's bulk viewset actions. Those
decorators are also what registers the actions with `permission_manager.registry`,
so `manage.py export_permission_registry` creates them in HRM. There is no
dynamic gate anywhere in this app.

This module answers a different question: *which* of the three upload formats may
this user use? The format chooser needs that up front so it can disable a card
and say why, rather than letting someone pick Excel and hit a 403. It returns
booleans and never raises.
"""
import logging

from permission_manager.client import HRMPermissionClient, resolve_hrm_user_id

from .constants import FORMAT_PERMISSION_ACTIONS

logger = logging.getLogger(__name__)


def _has_permission(request, feature, action, company_id=None):
    """Probe one permission. Any failure reads as "no" — same as the decorators."""
    user = getattr(request, 'user', None)
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    try:
        return bool(HRMPermissionClient.check_user_permission(
            user_id=resolve_hrm_user_id(user),
            feature=feature,
            action=action,
            company_id=company_id,
        ))
    except Exception:
        logger.debug(
            'Format capability probe failed for %s.%s', feature, action, exc_info=True,
        )
        return False


def allowed_formats(request, feature, company_id=None):
    """
    `{format: {'allowed': bool, 'action': str, 'reason': str}}` for the chooser.

    A user who may upload Excel but not CSV sees the CSV card greyed out with the
    permission it needs — which is a support answer, not a mystery.
    """
    result = {}
    for upload_format, action in FORMAT_PERMISSION_ACTIONS.items():
        allowed = _has_permission(request, feature, action, company_id=company_id)
        result[upload_format] = {
            'allowed': allowed,
            'action': action,
            'reason': '' if allowed else (
                f'You do not have the "{action}" permission for this module.'
            ),
        }
    return result
