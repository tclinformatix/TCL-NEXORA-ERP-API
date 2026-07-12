import logging

from django.contrib import messages
from django.contrib.admin.models import LogEntry, ADDITION, CHANGE
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from django.conf import settings
from audit.models import SyncAuditLog
from system_manager.services.email.email_service import AutomatedEmailService

logger = logging.getLogger(__name__)
User = get_user_model()

class NotificationService:
    """
    Service to handle notifications for sync operations
    Uses Django Admin Log Entries for in-app notifications
    """
    
    def __init__(self):
        self.admin_users = User.objects.filter(is_staff=True, is_active=True)
    
    def _create_admin_log(self, message, level='INFO'):
        """
        Create a log entry in Django admin for all admin users
        This appears in the Django admin dashboard.

        The entry is linked to the most recent SyncAuditLog row (if any) so the
        admin "object" link resolves to a real record instead of a dangling id.
        """
        content_type = ContentType.objects.get_for_model(SyncAuditLog)
        latest_id = (
            SyncAuditLog.objects.order_by('-started_at')
            .values_list('id', flat=True).first()
        )
        object_id = str(latest_id) if latest_id else None

        for user in self.admin_users:
            LogEntry.objects.create(
                user_id=user.id,
                content_type_id=content_type.id,
                object_id=object_id,
                object_repr=f"[{level}] HRM Sync Notification",
                action_flag=ADDITION,
                change_message=message
            )
    
    def _send_email_notification(self, subject, message):
        """
        Send email notification to configured admin email
        """
        if hasattr(settings, 'SYNC_NOTIFICATION_EMAIL') and settings.SYNC_NOTIFICATION_EMAIL:
            try:
                email_service = AutomatedEmailService()
                email_service.send_email(
                    to_emails=[settings.SYNC_NOTIFICATION_EMAIL],
                    subject=f"[ERP Sync] {subject}",
                    text_content=message,
                    purpose='default'
                )
            except Exception as e:
                logger.error("Failed to send email notification: %s", e)
    
    def notify_sync_failure(self, entity_type, error_message, task_id=None):
        """
        Notify admins about sync failure
        """
        message = f"""
        ❌ HRM Sync Failed - {entity_type}
        
        Error: {error_message}
        Task ID: {task_id or 'N/A'}
        
        Please check the Sync Audit Logs in the admin panel for more details.
        """
        
        self._create_admin_log(message, level='ERROR')
        self._send_email_notification(
            f"Sync Failed - {entity_type}",
            message
        )
    
    def notify_partial_sync_failure(self, entity_type, stats):
        """
        Notify admins about partial sync failure
        """
        message = f"""
        ⚠️ HRM Sync Partial Failure - {entity_type}
        
        Total Processed: {stats['processed']}
        ✅ Created: {stats['created']}
        🔄 Updated: {stats['updated']}
        ❌ Failed: {stats['failed']}
        
        Some records failed to sync. Please check the Sync Audit Logs for details.
        """
        
        self._create_admin_log(message, level='WARNING')
        
        # Only send email if failure rate is significant (>10%)
        failure_rate = stats['failed'] / stats['processed'] if stats['processed'] > 0 else 0
        if failure_rate > 0.1:
            self._send_email_notification(
                f"Partial Sync Failure - {entity_type}",
                message
            )
    
    def notify_full_sync_complete(self, results):
        """
        Notify admins about full sync completion.

        Accepts the per-entity ``sync_all`` result (each value is a stats dict, or
        ``None`` if that entity's pull raised) plus an ``overall_success`` flag and
        a ``failures`` map.
        """
        # Per-entity stats are every key whose value is a stats dict.
        entity_stats = {
            key: value for key, value in results.items()
            if isinstance(value, dict) and 'processed' in value
        }
        failures = results.get('failures', {})

        total_failed = sum(s.get('failed', 0) for s in entity_stats.values())
        had_error = (not results.get('overall_success', True)) or total_failed > 0
        status_emoji = "⚠️" if had_error else "✅"

        lines = [f"{status_emoji} HRM Sync (reconciliation) Completed", ""]
        for key in sorted(entity_stats):
            s = entity_stats[key]
            lines.append(
                f"{key.title()}: processed {s.get('processed', 0)}, "
                f"created {s.get('created', 0)}, updated {s.get('updated', 0)}, "
                f"failed {s.get('failed', 0)}")
        if failures:
            lines.append("")
            lines.append("Entities that errored entirely:")
            for key, err in failures.items():
                lines.append(f"  - {key}: {err}")
        lines.append("")
        lines.append("Check the Sync Audit Logs in the admin panel for details.")
        message = "\n".join(lines)

        level = 'WARNING' if had_error else 'INFO'
        self._create_admin_log(message, level=level)
        self._send_email_notification("Sync Summary", message)
    
    def notify_service_down(self, service_name):
        """
        Notify admins that HRM service is down
        """
        message = f"""
        🔴 {service_name} Service Down
        
        The {service_name} service is not responding to health checks.
        Sync operations will be retried automatically.
        
        Please check the {service_name} service status.
        """
        
        self._create_admin_log(message, level='CRITICAL')
        self._send_email_notification(
            f"{service_name} Service Down",
            message
        )