"""
Notification dispatch helper for the Planning & Forecasting module.

``dispatch_notification`` writes the ERP-side ``Notification`` ledger row and then
attempts delivery through HRM (``sync_provider/send-notification/`` — the same path
the signatory engine uses). It is **best-effort**: a delivery failure flips the row
to ``failed`` and is swallowed, never raising into the caller's transaction. Reused
across phases (risk escalation, communication activities, meetings, mentions, …).
"""

import logging

from django.contrib.contenttypes.models import ContentType
from django.utils.timezone import now

logger = logging.getLogger(__name__)


def project_page_link(document, page):
    """``page`` under the document's project workspace, or '' when it belongs to no project."""
    from system_manager.signatory_layer.models import project_code_of
    code = project_code_of(document)
    return f"planning-forecasting/projects/{code}/{page}" if code else ''


def dispatch_notification(recipient_employee, title, body=None, category='system',
                          link=None, content_object=None, channel='hrm'):
    """
    Persist a ``Notification`` for ``recipient_employee`` and try to deliver it via HRM.

    Returns the ``Notification`` instance (status ``sent`` / ``failed`` / ``queued``).
    Never raises — a None recipient or any delivery error is logged and swallowed.
    """
    from ..models import Notification

    if recipient_employee is None:
        logger.warning("dispatch_notification called with no recipient; skipped.")
        return None

    content_type = None
    object_id = None
    if content_object is not None:
        content_type = ContentType.objects.get_for_model(content_object.__class__)
        object_id = str(content_object.pk)

    notification = Notification.objects.create(
        recipient_employee=recipient_employee, title=title, body=body,
        category=category, link=link, channel=channel, status='queued',
        content_type=content_type, object_id=object_id,
    )

    if channel == 'in_app':
        # In-app only: the ledger row IS the delivery.
        notification.status = 'sent'
        notification.sent_at = now()
        notification.save(update_fields=['status', 'sent_at'])
        return notification

    try:
        from sync_consumer.utils import HRMServiceClient
        HRMServiceClient().post('sync_provider/send-notification/', {
            'employee_id': recipient_employee.employee_id,
            'company_id': recipient_employee.company_reference_id,
            'link': link or '',
            'title': title,
            'description': body or title,
        })
        notification.status = 'sent'
        notification.sent_at = now()
        notification.save(update_fields=['status', 'sent_at'])
    except Exception as e:  # pragma: no cover - defensive
        logger.warning(f"Notification {notification.pk} delivery failed: {e}")
        notification.status = 'failed'
        notification.save(update_fields=['status'])

    return notification
