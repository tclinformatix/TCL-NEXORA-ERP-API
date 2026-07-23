from django.db import models
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from django.utils import timezone
from django.conf import settings
import uuid

class CRUDLogManager(models.Manager):
    """
    Custom manager for CRUDLog with utility methods for querying audit logs
    """
    
    def for_object(self, obj):
        """
        Get all audit logs for a specific object
        
        Args:
            obj: Any Django model instance
            
        Returns:
            QuerySet of CRUDLog entries for the object
        """
        content_type = ContentType.objects.get_for_model(obj.__class__)
        return self.filter(
            content_type=content_type,
            object_id=str(obj.pk)
        )
    
    def for_model(self, model_class):
        """
        Get all audit logs for a specific model type
        
        Args:
            model_class: Django model class
            
        Returns:
            QuerySet of CRUDLog entries for the model
        """
        content_type = ContentType.objects.get_for_model(model_class)
        return self.filter(content_type=content_type)
    
    def by_user(self, user):
        """
        Get all audit logs by a specific user
        
        Args:
            user: ERPUserModel or EmployeeModelSnapshot instance
            
        Returns:
            QuerySet of CRUDLog entries by the user
        """
        user_content_type = ContentType.objects.get_for_model(user.__class__)
        return self.filter(
            user_content_type=user_content_type,
            user_id=str(user.pk)
        )
    
    def by_action(self, action):
        """
        Get all audit logs for a specific action type
        
        Args:
            action: Action string (CREATE, UPDATE, DELETE, etc.)
            
        Returns:
            QuerySet of CRUDLog entries for the action
        """
        return self.filter(action=action)
    
    def in_date_range(self, start_date=None, end_date=None):
        """
        Get audit logs within a date range
        
        Args:
            start_date: Start datetime (inclusive)
            end_date: End datetime (inclusive)
            
        Returns:
            QuerySet of CRUDLog entries within the date range
        """
        queryset = self.all()
        
        if start_date:
            queryset = queryset.filter(timestamp__gte=start_date)
        
        if end_date:
            queryset = queryset.filter(timestamp__lte=end_date)
        
        return queryset
    
    def recent(self, limit=10):
        """
        Get most recent audit logs
        
        Args:
            limit: Number of recent logs to return
            
        Returns:
            QuerySet of recent CRUDLog entries
        """
        return self.all()[:limit]
    
    def summary_for_object(self, obj, limit=10):
        """
        Get a summary of recent changes for an object
        
        Args:
            obj: Django model instance
            limit: Number of recent changes to include
            
        Returns:
            QuerySet of recent CRUDLog entries for the object
        """
        return self.for_object(obj).order_by('-timestamp')[:limit]

class CRUDLog(models.Model):
    """
    Enhanced audit log model using Generic Foreign Keys to track any object
    and any user type (ERPUserModel or EmployeeModelSnapshot)
    """
    
    ACTION_CHOICES = (
        ('CREATE', 'Create'),
        ('UPDATE', 'Update'),
        ('DELETE', 'Delete'),
        ('APPROVE', 'Approve'),
        ('REJECT', 'Reject'),
        ('ARCHIVE', 'Archive'),
        ('GENERATE', 'Generate'),
        ('DOWNLOAD', 'Download'),
    )
    
    USER_TYPE_CHOICES = (
        ('DJANGO_AUTH', 'Django Auth User'),
        ('HRM_USER', 'HRM User'),
    )
    
    # Primary Key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Generic Foreign Key for the user (can be ERPUserModel or EmployeeModelSnapshot)
    user_type = models.CharField(
        max_length=20, 
        choices=USER_TYPE_CHOICES,
        help_text="Type of user who performed the action"
    )
    user_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='audit_log_users',
        help_text="Content type of the user model"
    )
    user_id = models.CharField(
        max_length=255,
        help_text="ID of the user who performed the action"
    )
    user = GenericForeignKey('user_content_type', 'user_id')
    
    # User display information (cached for performance and data integrity)
    user_display_name = models.CharField(
        max_length=255,
        help_text="Display name of user at time of action"
    )
    
    # Generic Foreign Key for the object being modified
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        related_name='audit_logs',
        help_text="Content type of the object being tracked"
    )
    object_id = models.CharField(
        max_length=255,
        help_text="ID of the object being tracked"
    )
    content_object = GenericForeignKey('content_type', 'object_id')
    
    # Object display information (cached)
    object_display_name = models.CharField(
        max_length=255,
        help_text="Display name of object at time of action"
    )
    
    # Action details
    action = models.CharField(max_length=20, choices=ACTION_CHOICES)
    operation = models.TextField(
        blank=True,
        null=True,
        help_text="Optional description of the operation"
    )
    
    # Change tracking
    changes = models.JSONField(
        null=True,
        blank=True,
        help_text="JSON representation of changes made"
    )
    
    # Metadata
    timestamp = models.DateTimeField(default=timezone.now, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True, null=True)
    
    # Additional context
    additional_context = models.JSONField(
        null=True,
        blank=True,
        help_text="Any additional context data"
    )
    
    # Manager
    objects = CRUDLogManager()
    
    class Meta:
        verbose_name = "CRUD Log"
        verbose_name_plural = "CRUD Logs"
        ordering = ['-timestamp']
        indexes = [
            models.Index(fields=['user_content_type', 'user_id']),
            models.Index(fields=['content_type', 'object_id']),
            models.Index(fields=['action']),
            models.Index(fields=['timestamp']),
            models.Index(fields=['user_type']),
        ]
    
    def __str__(self):
        return f"{self.get_action_display()} on {self.object_display_name} by {self.user_display_name} at {self.timestamp}"
    
    def get_user_type_display_verbose(self):
        """Get a more descriptive user type"""
        if self.user_type == 'HRM_USER':
            return "HRM User"
        return "Django Auth User"
    
    def get_changed_fields(self):
        """
        Get list of fields that were changed
        
        Returns:
            List of field names that were modified
        """
        if not self.changes:
            return []
        return list(self.changes.keys())
    
    def get_change_summary(self):
        """
        Get a human-readable summary of changes
        
        Returns:
            String summarizing the changes
        """
        if not self.changes:
            return "No changes recorded"
        
        changed_fields = self.get_changed_fields()
        count = len(changed_fields)
        
        if count == 0:
            return "No changes recorded"
        elif count == 1:
            return f"Changed: {changed_fields[0]}"
        elif count <= 3:
            return f"Changed: {', '.join(changed_fields)}"
        else:
            return f"Changed {count} fields: {', '.join(changed_fields[:3])}, ..."

class SyncAuditLog(models.Model):
    """
    Audit log for all sync operations
    """
    SYNC_TYPES = (
        ('pull', 'Pull Sync'),
        ('push', 'Push Sync (Webhook)'),
    )
    
    SYNC_STATUS = (
        ('success', 'Success'),
        ('partial', 'Partial Success'),
        ('failed', 'Failed'),
    )
    
    ENTITY_TYPES = (
        ('company', 'Company'),
        ('location', 'Location'),
        ('employee', 'Employee'),
        # Planning & Forecasting — Resource Planning (Phase 2)
        ('resource', 'Resource'),
        ('leave', 'Leave'),
        ('attendance', 'Attendance'),
        ('shift', 'Shift'),
        ('skill', 'Skill'),
        ('pay_rate', 'Pay Rate'),
        ('hrm_task', 'HRM Task (Signatory Bridge)'),
    )
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sync_type = models.CharField(max_length=10, choices=SYNC_TYPES)
    entity_type = models.CharField(max_length=20, choices=ENTITY_TYPES)
    sync_status = models.CharField(max_length=10, choices=SYNC_STATUS)
    
    records_processed = models.IntegerField(default=0)
    records_created = models.IntegerField(default=0)
    records_updated = models.IntegerField(default=0)
    records_failed = models.IntegerField(default=0)
    
    error_message = models.TextField(blank=True, null=True)
    error_details = models.JSONField(blank=True, null=True)  # Store detailed errors
    
    started_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(blank=True, null=True)
    duration_seconds = models.FloatField(blank=True, null=True)
    
    triggered_by = models.CharField(max_length=50, blank=True)  # 'celery_schedule', 'webhook', 'manual'
    
    class Meta:
        verbose_name = 'Sync Audit Log'
        verbose_name_plural = 'Sync Audit Logs'
        ordering = ['-started_at']
    
    def __str__(self):
        return f"{self.sync_type} - {self.entity_type} - {self.sync_status} ({self.started_at})"