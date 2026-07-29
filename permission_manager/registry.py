"""
Import-time registry of every permission this service enforces.

Mirrors `manage_permissions/registry.py` in HRM. Its purpose here is different
though: HRM owns the Feature/Action/Permission tables, and until now the only
way a feature came into existence was by being a key in the HRM *frontend's*
menu file. ERP features were never menu keys, so decorators like
`@require_hrm_permission('requisition', 'view')` guarded a feature that could
not exist — a permanent 403 for every non-superuser, with nothing reporting it.

`manage.py export_permission_registry` pushes this snapshot to HRM, which
creates the rows under a per-service root. ERP now declares its own features.
"""
import logging
from collections import defaultdict

logger = logging.getLogger(__name__)

# feature name -> {(action name, "module.Class.method")}
PERMISSION_REGISTRY = defaultdict(set)


def register_requirement(features, actions, source=None):
    """Record that `source` requires any of `features` x `actions`."""
    try:
        if isinstance(features, str) or features is None:
            features = [features]
        if isinstance(actions, str) or actions is None:
            actions = [actions]

        for feature in features:
            if not feature or not isinstance(feature, str):
                continue
            for act in actions:
                action_name = act if isinstance(act, str) and act else 'view'
                PERMISSION_REGISTRY[feature].add((action_name, source or ''))
    except Exception:
        logger.exception("Failed to register permission requirement (%r, %r)", features, actions)


def iter_pairs():
    for feature, entries in PERMISSION_REGISTRY.items():
        for action_name, _source in entries:
            yield feature, action_name


def snapshot(service=None):
    """Serializable view, matching the payload HRM's sync-registry endpoint accepts."""
    from django.conf import settings

    features = {}
    for feature, entries in PERMISSION_REGISTRY.items():
        features[feature] = {
            'actions': sorted({action for action, _ in entries}),
            'sources': sorted({source for _, source in entries if source}),
        }
    return {
        'service': service or getattr(settings, 'SERVICE_NAME', 'erp'),
        'features': features,
    }


def load_all_permission_modules():
    """Resolving the root URLConf imports every view, which runs every decorator."""
    from django.urls import get_resolver

    _ = get_resolver().url_patterns
    return len(PERMISSION_REGISTRY)
