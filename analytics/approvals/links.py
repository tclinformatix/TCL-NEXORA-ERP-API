"""
Where an approval row sends the user when they click it.

Reuses `NOTIFICATION_APPROVAL_LINK_DICT` from
`system_manager/signatory_layer/models.py` -- the table that already backs
approval notification emails -- keyed exactly as `notify_current_layer` keys it,
via `capfirst(verbose_name)`. Sharing the table is the point: if the Approval
Center kept its own list, a route change would be fixed in one place and quietly
break the other, and nobody would notice until someone clicked a stale link in
an email.

Paths are returned RELATIVE. The frontend prefixes its own origin, so the same
payload works in development, behind a reverse proxy, and from a phone -- unlike
the code this replaces, which baked `DEVELOPMENT_BASE_LINK` /
`PRODUCTION_BASE_LINK` into the response body off an environment variable read
inside a loop.
"""
import logging

from django.utils.text import capfirst

from system_manager.signatory_layer.models import NOTIFICATION_APPROVAL_LINK_DICT

logger = logging.getLogger(__name__)


def link_key(content_type):
    """The `NOTIFICATION_APPROVAL_LINK_DICT` key for a content type."""
    model_class = content_type.model_class()
    if model_class is None:
        return None
    return capfirst(model_class._meta.verbose_name)


def label_for(content_type):
    """Human-facing name for a module group, e.g. 'Purchase Order'."""
    return link_key(content_type) or content_type.model.replace('_', ' ').title()


def deep_link(content_type, object_id, company_id=None, extra=None):
    """
    The relative frontend path for one approval, or `None`.

    `None` rather than a guessed path when the template needs context this
    layer does not have. Several planning-and-forecasting routes interpolate
    `{project_code}` or `{risk_id}`, which are only knowable by loading the task
    itself -- and loading thirty tasks to build one list is exactly the N+1 this
    feature exists to avoid. A missing link renders as a non-clickable row; a
    wrong link sends someone to a 404 and looks like data loss.
    """
    template = NOTIFICATION_APPROVAL_LINK_DICT.get(link_key(content_type))
    if not template:
        return None

    values = {'id': object_id, 'company_id': company_id or ''}
    if extra:
        values.update(extra)

    try:
        return template.format(**values)
    except (KeyError, IndexError):
        # The template needs something we do not have. Expected for the
        # project-scoped routes; logged at debug so it does not become noise.
        logger.debug(
            'No deep link for %s: template %r needs more context than the '
            'approval row carries.', link_key(content_type), template,
        )
        return None
