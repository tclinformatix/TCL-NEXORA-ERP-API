"""
Approval handlers registered by the apps that own an approvable document.

The signatory dispatch in ``erp_signatory_approval/utils.py`` grew one ``elif`` per document,
repeated in three functions, plus hand-kept entries in ``NOTIFICATION_APPROVAL_LINK_DICT`` and the
Approval Center's ``MODULE_BY_MODEL``. A document registered here needs none of that: the app calls
``register_approval_handler`` from its ``AppConfig.ready()`` and the dispatch, the notification /
Approval Center link and the Approval Center module group all come from that one call.

The handler is a class exposing three static methods taking the document's primary key:
``post_approval_logic``, ``post_rejection_logic`` and ``get_main_status`` (lower-case status).
"""
from django.utils.module_loading import import_string
from django.utils.text import capfirst

_HANDLERS = {}


def register_approval_handler(model_class, handler_path, route, module):
    """
    Register ``model_class`` as approvable.

    ``handler_path``  dotted path to the handler class (imported lazily, on first dispatch).
    ``route``         frontend path template without a leading slash; ``{id}`` and
                      ``{company_id}`` are filled when a link is rendered.
    ``module``        Approval Center group label, e.g. 'Sales'.
    """
    from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT
    from analytics.approvals.service import MODULE_BY_MODEL

    model_name = model_class._meta.model_name
    existing = _HANDLERS.get(model_name)
    if existing and existing['model'] is not model_class:
        raise ValueError(
            f'Approval handler clash: {model_name} is already registered for {existing["model"]!r}.')
    _HANDLERS[model_name] = {'model': model_class, 'path': handler_path, 'handler': None}
    NOTIFICATION_APPROVAL_LINK_DICT[capfirst(model_class._meta.verbose_name)] = route
    MODULE_BY_MODEL[model_name] = module


def get_approval_handler(model_name):
    """The registered handler class for a ContentType model name, or None."""
    entry = _HANDLERS.get(model_name)
    if entry is None:
        return None
    if entry['handler'] is None:
        entry['handler'] = import_string(entry['path'])
    return entry['handler']


def registered_models():
    """Model classes registered as approvable (for tests and admin pickers)."""
    return [entry['model'] for entry in _HANDLERS.values()]
