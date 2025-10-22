from django.contrib import messages
from django.contrib.admin.models import LogEntry, ADDITION, CHANGE
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from django.conf import settings
from audit.models import SyncAuditLog
from system_manager.services.email.email_service import AutomatedEmailService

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
        This appears in the Django admin dashboard
        """
        content_type = ContentType.objects.get_for_model(SyncAuditLog)
        
        for user in self.admin_users:
            LogEntry.objects.create(
                user_id=user.id,
                content_type_id=content_type.id,
                object_id=1,  # Dummy ID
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
                print(f"Failed to send email notification: {str(e)}")
    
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
        Notify admins about full sync completion
        """
        companies = results.get('companies', {})
        locations = results.get('locations', {})
        employees = results.get('employees', {})
        
        total_failed = (
            companies.get('failed', 0) + 
            locations.get('failed', 0) + 
            employees.get('failed', 0)
        )
        
        status_emoji = "✅" if total_failed == 0 else "⚠️"
        
        message = f"""
        {status_emoji} Daily HRM Sync Completed
        
        📊 Companies:
        - Processed: {companies.get('processed', 0)}
        - Created: {companies.get('created', 0)}
        - Updated: {companies.get('updated', 0)}
        - Failed: {companies.get('failed', 0)}
        
        📍 Locations:
        - Processed: {locations.get('processed', 0)}
        - Created: {locations.get('created', 0)}
        - Updated: {locations.get('updated', 0)}
        - Failed: {locations.get('failed', 0)}
        
        👥 Employees:
        - Processed: {employees.get('processed', 0)}
        - Created: {employees.get('created', 0)}
        - Updated: {employees.get('updated', 0)}
        - Failed: {employees.get('failed', 0)}
        
        Check the admin panel for detailed audit logs.
        """
        
        level = 'INFO' if total_failed == 0 else 'WARNING'
        self._create_admin_log(message, level=level)
        
        # Send email summary daily
        self._send_email_notification(
            "Daily Sync Summary",
            message
        )
    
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