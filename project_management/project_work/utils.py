from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from decimal import Decimal

from ..models import ProjectType, Project, ProjectWorks
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from ..serializers.project_work_serializers import *
from audit.mixins import AuditLogMixin

import logging
logger = logging.getLogger(__name__)


class ProjectWorkUtils:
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
    
    def fetch_project_works(self, project_code=None, filters=None):
        """Fetch project works with optional filters"""
        try:
            queryset = ProjectWorks.objects.select_related(
                'project', 'project__project_type',
                'parent_work'
            ).prefetch_related('sub_works')
            
            # Filter by project if specified
            if project_code:
                queryset = queryset.filter(project__project_code=project_code)
            else:
                # Filter by company
                company = self._get_user_company()
                queryset = queryset.filter(project__project_type__company=company)
            
            # Apply additional filters
            if filters:
                if filters.get('status'):
                    queryset = queryset.filter(project_work_status=filters['status'])
                if filters.get('parent_work'):
                    queryset = queryset.filter(parent_work__project_work_id=filters['parent_work'])
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(project_work_name__icontains=search_term) |
                        Q(project_work_id__icontains=search_term)
                    )
            
            queryset = queryset.order_by('created_at')
            serializer = ProjectWorksListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    def get_project_work_detail(self, work_id):
        """Get detailed information about a project work"""
        try:
            work = ProjectWorks.objects.select_related(
                'project', 'project__project_type',
                'parent_work'
            ).prefetch_related('sub_works').get(project_work_id=work_id)
            
            serializer = ProjectWorksDetailSerializer(work)
            return serializer.data
        except ProjectWorks.DoesNotExist:
            raise ValidationError(f"Project work with ID {work_id} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project_work(self, payload):
        """Create a new project work"""
        try:
            serializer = ProjectWorksCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectWorksDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project_work(self, work, payload):
        """Update an existing project work"""
        try:
            previous_data = ProjectWorksDetailSerializer(work).data
            
            serializer = ProjectWorksUpdateSerializer(work, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectWorksDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project work updated successfully.", ProjectWorksDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project_work(self, work):
        """Delete a project work"""
        try:
            # Check if there are sub-works under this work
            sub_works_count = work.sub_works.count()
            if sub_works_count > 0:
                return False, f"Cannot delete work. {sub_works_count} sub-work(s) are under this work."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=work
            )
            
            work.delete()
            return True, "Project work deleted successfully."
        except Exception:
            raise

    @transaction.atomic
    def change_work_status(self, work, new_status):
        """Change the status of a project work"""
        try:
            if new_status not in dict(ProjectWorks.PROJECT_WORK_STATUS_CHOICES):
                return False, f"Invalid status: {new_status}"
            
            previous_data = ProjectWorksDetailSerializer(work).data
            old_status = work.project_work_status
            
            work.project_work_status = new_status
            work.save()
            
            # Log audit action
            changed_data = ProjectWorksDetailSerializer(work).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=work,
                changes=changes,
                operation=f"Status change from {old_status} to {new_status}"
            )
            
            return True, f"Work status changed from {old_status} to {new_status}."
        except Exception:
            raise