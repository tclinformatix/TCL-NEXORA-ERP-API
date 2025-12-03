from django.core.exceptions import ValidationError
from django.db import transaction

from ..models import ProjectType
from snapshot.models import CompanyModelSnapShot
from ..serializers.project_type_serializers import *

from audit.mixins import AuditLogMixin

import logging
logger = logging.getLogger(__name__)


class ProjectTypeUtils:
    """Utils for Project operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company_id = user_data.get('company_id')
            if not company_id:
                raise ValidationError("User company not found.")
            
            company = CompanyModelSnapShot.objects.get(reference_id=company_id, health='active')
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    
    def fetch_project_types(self, company=None):
        """Fetch all project types for a company"""
        try:
            if not company:
                company = self._get_user_company()
            
            queryset = ProjectType.objects.filter(
                company=company
            ).select_related('company').order_by('type_name')
            
            serializer = ProjectTypeListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    def get_project_type_detail(self, project_type_id):
        """Get detailed information about a project type"""
        try:
            project_type = ProjectType.objects.select_related('company').get(id=project_type_id)
            serializer = ProjectTypeDetailSerializer(project_type)
            return serializer.data
        except ProjectType.DoesNotExist:
            raise ValidationError(f"Project type with ID {project_type_id} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project_type(self, payload):
        """Create a new project type"""
        try:
            serializer = ProjectTypeCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectTypeDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project_type(self, project_type, payload):
        """Update an existing project type"""
        try:
            previous_data = ProjectTypeDetailSerializer(project_type).data
            
            serializer = ProjectTypeUpdateSerializer(project_type, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectTypeDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project type updated successfully.", ProjectTypeDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project_type(self, project_type):
        """Delete a project type (soft delete or archive)"""
        try:
            # Check if there are projects using this type
            project_count = project_type.project_set.count()
            if project_count > 0:
                return False, f"Cannot delete project type. {project_count} project(s) are using this type."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=project_type
            )
            
            project_type.delete()
            return True, "Project type deleted successfully."
        except Exception:
            raise