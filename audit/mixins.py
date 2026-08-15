import json
import logging
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone
from django_countries.fields import Country
from decimal import Decimal
from datetime import date, datetime, time
from uuid import UUID
from django.core.files.base import File
from django.core.files.uploadedfile import InMemoryUploadedFile, TemporaryUploadedFile
from django.db import models

logger = logging.getLogger(__name__)


class AuditLogMixin:
    """
    Enhanced mixin to add audit logging functionality to ViewSets.
    Uses Generic Foreign Keys to track any object and any user type.
    """

    def log_action(self, request, action, instance, 
                   changes=None, operation=None, additional_context=None):
        """
        Log CRUD action to audit trail using Generic Foreign Keys

        Args:
            request: HTTP request object
            action: Action type ('CREATE', 'UPDATE', 'DELETE', 'APPROVE', 'REJECT', 'ARCHIVE', 'GENERATE', 'DOWNLOAD')
            instance: The model instance being operated on
            changes: Dictionary of changes made (for CREATE/UPDATE/DELETE)
            operation: Optional description of the operation performed
            additional_context: Any additional context to store (dict)

        Never raises: audit logging must not fail the operation it is recording.

        The ``atomic`` block below is what makes that promise true. Almost every caller runs
        inside a transaction, and on PostgreSQL a failed statement aborts the whole
        transaction — so catching the exception here was not enough. The INSERT had already
        poisoned the transaction, and the *next* query, somewhere in the caller, died with a
        confusing ``TransactionManagementError`` that pointed nowhere near the audit log.
        Wrapping the INSERT in its own savepoint means a failure rolls back only the INSERT
        and the caller's transaction survives intact.
        """
        try:
            from audit.models import CRUDLog
            from audit.utils import UserTypeHandler
            from system_manager.utils.private_user_data_utils import PrivateUserData
            
            # Get user from request - enhanced to handle HRM authentication
            user = self._get_user_from_request(request)
            
            # Prepare user data
            user_data = UserTypeHandler.prepare_user_data(user)
            
            # Get IP address
            ip_address = PrivateUserData._get_client_ip(request) if hasattr(PrivateUserData, '_get_client_ip') else self._get_client_ip(request)
            
            # Get user agent
            user_agent = request.META.get('HTTP_USER_AGENT', '')
            
            # Get content type and object info for the instance
            content_type = ContentType.objects.get_for_model(instance.__class__)
            object_id = str(instance.pk)
            object_display_name = str(instance)
            
            # Make changes JSON serializable
            if changes:
                changes = self.make_json_serializable(changes)
            
            # Make additional context JSON serializable
            if additional_context:
                additional_context = self.make_json_serializable(additional_context)
            
            # Savepoint: see the docstring. Without it a failed INSERT takes the caller's
            # transaction down with it.
            with transaction.atomic():
                CRUDLog.objects.create(
                    user_type=user_data['user_type'],
                    user_content_type=user_data['user_content_type'],
                    user_id=user_data['user_id'],
                    user_display_name=user_data['user_display_name'],
                    content_type=content_type,
                    object_id=object_id,
                    object_display_name=object_display_name,
                    action=action,
                    timestamp=timezone.now(),
                    ip_address=ip_address,
                    user_agent=user_agent,
                    changes=changes,
                    operation=operation,
                    additional_context=additional_context
                )
        except Exception as e:
            # Log the error but don't fail the main operation
            logger.warning(
                "Failed to create audit log for %s on %s: %s",
                action, getattr(instance, 'pk', instance), e,
            )
    
    def _get_client_ip(self, request):
        """
        Fallback method to get client IP address
        
        Args:
            request: HTTP request object
            
        Returns:
            str: IP address
        """
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
    
    def _get_user_from_request(self, request):
        """
        Enhanced method to get user from request - handles both HRM and Django auth
        
        Supports middleware setup where:
        - HRM users: request.user = ERPUser(user_data) [from JWT via HRMAuthenticationMiddleware]
        - Django users: request.user = ERPUserModel instance [from session auth]
        - Anonymous: request.user = AnonymousUser
        
        Args:
            request: HTTP request object
            
        Returns:
            User instance (ERPUser, ERPUserModel, EmployeeModelSnapshot) or None
        """
        # Check if request has user attribute
        if not hasattr(request, 'user'):
            return None
        
        user = request.user
        
        # Check if user is anonymous (not authenticated)
        if hasattr(user, '__class__') and user.__class__.__name__ == 'AnonymousUser':
            return None
        
        # Check authentication status
        if hasattr(user, 'is_authenticated'):
            # Handle both property and method (older Django versions)
            if callable(user.is_authenticated):
                is_auth = user.is_authenticated()
            else:
                is_auth = user.is_authenticated
            
            if not is_auth:
                return None
        
        # At this point, we have an authenticated user
        # Could be ERPUser (from HRM JWT) or ERPUserModel (from Django auth)
        return user

    def make_json_serializable(self, data):
        """
        Recursively convert data to JSON serializable types.
        Handles all common Django data types that cause JSON serialization issues.
        """
        if data is None:
            return None

        if isinstance(data, dict):
            return {key: self.make_json_serializable(value) for key, value in data.items()}
        elif isinstance(data, (list, tuple)):
            return [self.make_json_serializable(item) for item in data]
        else:
            # Handle different data types
            if isinstance(data, Decimal):
                return str(data)
            elif isinstance(data, (date, datetime)):
                return data.isoformat()
            elif isinstance(data, time):
                return data.isoformat()
            elif isinstance(data, UUID):
                return str(data)
            elif isinstance(data, (InMemoryUploadedFile, TemporaryUploadedFile)):
                return {
                    'filename': data.name,
                    'size': data.size,
                    'content_type': data.content_type,
                    'file_uploaded': True
                }
            elif isinstance(data, File):
                return {
                    'filename': data.name if data.name else None,
                    'url': data.url if hasattr(data, 'url') and data else None,
                    'file_field': True
                }
            elif isinstance(data, Country):
                return str(data)
            elif hasattr(data, '__dict__') and hasattr(data, '_meta'):
                # Handle Django model instances
                return f"{data._meta.model_name}:{str(data)}"
            elif hasattr(data, '__dict__'):
                # Handle other objects with dict representation
                return str(data)
            else:
                # Try to JSON serialize, fallback to string if it fails
                try:
                    json.dumps(data)
                    return data
                except (TypeError, ValueError):
                    return str(data)

    def _get_changes(self, old_data, new_data):
        """
        Compare old and new data to identify changes

        Args:
            old_data: Dictionary of old field values
            new_data: Dictionary of new field values

        Returns:
            Dictionary containing changed fields with old and new values
        """
        changes = {}

        # Get all unique keys from both dictionaries
        all_keys = set(old_data.keys()) | set(new_data.keys())

        for key in all_keys:
            old_value = old_data.get(key)
            new_value = new_data.get(key)

            # Skip timestamp fields and ID fields for change tracking
            if key in ['created_at', 'updated_at', 'id']:
                continue

            # Compare values (handle None values)
            if old_value != new_value:
                changes[key] = {
                    'old': old_value,
                    'new': new_value
                }

        return changes if changes else None
    
    def perform_create(self, serializer):
        """
        Override to add audit logging on create
        """
        instance = serializer.save()
        
        # Log the creation
        self.log_action(
            request=self.request,
            action='CREATE',
            instance=instance,
            changes={'created': self.make_json_serializable(serializer.data)},
            operation=f"Created {instance._meta.verbose_name}"
        )
        
        return instance
    
    def perform_update(self, serializer):
        """
        Override to add audit logging on update
        """
        # Get old data before update
        old_instance = self.get_object()
        old_data = self._get_instance_data(old_instance)
        
        # Perform update
        instance = serializer.save()
        
        # Get new data after update
        new_data = self._get_instance_data(instance)
        
        # Calculate changes
        changes = self._get_changes(old_data, new_data)
        
        # Log the update
        if changes:
            self.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes,
                operation=f"Updated {instance._meta.verbose_name}"
            )
        
        return instance
    
    def perform_destroy(self, instance):
        """
        Override to add audit logging on delete
        """
        # Get data before deletion
        deleted_data = self._get_instance_data(instance)
        instance_str = str(instance)
        
        # Log the deletion BEFORE actually deleting
        self.log_action(
            request=self.request,
            action='DELETE',
            instance=instance,
            changes={'deleted': deleted_data},
            operation=f"Deleted {instance._meta.verbose_name}: {instance_str}"
        )
        
        # Perform deletion
        instance.delete()
    
    def _get_instance_data(self, instance):
        """
        Extract data from model instance as dictionary
        
        Args:
            instance: Django model instance
            
        Returns:
            dict: Dictionary of field names and values
        """
        data = {}
        for field in instance._meta.fields:
            field_name = field.name
            field_value = getattr(instance, field_name, None)
            data[field_name] = self.make_json_serializable(field_value)
        
        return data


class AuditableModelMixin(models.Model):
    """
    Mixin to add audit log retrieval methods to any Django model
    """
    
    class Meta:
        abstract = True
    
    def get_audit_logs(self, limit=None, action=None, start_date=None, end_date=None):
        """
        Get audit logs for this instance
        
        Args:
            limit: Maximum number of logs to return
            action: Filter by specific action
            start_date: Filter logs after this date
            end_date: Filter logs before this date
            
        Returns:
            QuerySet of CRUDLog entries
        """
        from audit.utils import get_audit_logs_for_object
        return get_audit_logs_for_object(
            self, 
            limit=limit, 
            action=action, 
            start_date=start_date, 
            end_date=end_date
        )
    
    def get_audit_summary(self, limit=10):
        """
        Get a summary of recent changes for this instance
        
        Args:
            limit: Number of recent changes to include
            
        Returns:
            Dictionary containing summary information
        """
        from audit.utils import get_audit_summary_for_object
        return get_audit_summary_for_object(self, limit=limit)
    
    def get_last_modified_info(self):
        """
        Get information about the last modification
        
        Returns:
            Dictionary with last modification details or None
        """
        from audit.models import CRUDLog
        
        last_log = CRUDLog.objects.for_object(self).first()
        
        if not last_log:
            return None
        
        return {
            'action': last_log.action,
            'timestamp': last_log.timestamp,
            'user': last_log.user_display_name,
            'user_type': last_log.user_type,
            'changes': last_log.get_change_summary()
        }
    
    def get_creation_info(self):
        """
        Get information about when and by whom this object was created
        
        Returns:
            Dictionary with creation details or None
        """
        from audit.models import CRUDLog
        
        create_log = CRUDLog.objects.for_object(self).filter(action='CREATE').first()
        
        if not create_log:
            return None
        
        return {
            'timestamp': create_log.timestamp,
            'user': create_log.user_display_name,
            'user_type': create_log.user_type,
            'ip_address': create_log.ip_address
        }
    
    def get_modification_count(self):
        """
        Get the total number of modifications to this object
        
        Returns:
            int: Number of audit log entries
        """
        from audit.models import CRUDLog
        return CRUDLog.objects.for_object(self).count()