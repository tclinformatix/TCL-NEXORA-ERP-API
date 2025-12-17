from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from ..models import Project
from snapshot.models import CompanyModelSnapShot
from ..serializers.project_serializers import *
from audit.mixins import AuditLogMixin

import logging
logger = logging.getLogger(__name__)

class ProjectUtils:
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
    
    def fetch_projects(self, filters=None):
        """Fetch all projects with optional filters"""
        try:
            company = self._get_user_company()
            
            queryset = Project.objects.filter(
                project_type__company=company
            ).select_related(
                'project_type', 'project_type__company',
                'project_location', 'manager'
            ).prefetch_related('works')
            
            # Apply filters if provided
            if filters:
                if filters.get('project_type'):
                    queryset = queryset.filter(project_type__id=filters['project_type'])
                if filters.get('location'):
                    queryset = queryset.filter(project_location__id=filters['location'])
                if filters.get('manager'):
                    queryset = queryset.filter(manager__employee_id=filters['manager'])
                if filters.get('search'):
                    search_term = filters['search']
                    queryset = queryset.filter(
                        Q(project_name__icontains=search_term) |
                        Q(project_code__icontains=search_term) |
                        Q(short_name__icontains=search_term)
                    )
            
            queryset = queryset.order_by('-created_at')
            serializer = ProjectListSerializer(queryset, many=True)
            return serializer.data
        except Exception:
            raise

    def get_project_detail(self, project_code):
        """Get detailed information about a project"""
        try:
            project = Project.objects.select_related(
                'project_type', 'project_type__company',
                'project_location', 'manager'
            ).prefetch_related('works').get(project_code=project_code)
            
            serializer = ProjectDetailSerializer(project)
            return serializer.data
        except Project.DoesNotExist:
            raise ValidationError(f"Project with code {project_code} not found.")
        except Exception:
            raise

    @transaction.atomic
    def create_project(self, payload):
        """Create a new project"""
        try:
            serializer = ProjectCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',
                instance=instance
            )
            
            return ProjectDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def update_project(self, project, payload):
        """Update an existing project"""
        try:
            previous_data = ProjectDetailSerializer(project).data
            
            serializer = ProjectUpdateSerializer(project, data=payload, partial=True)
            serializer.is_valid(raise_exception=True)
            instance = serializer.save()
            
            # Log audit action
            changed_data = ProjectDetailSerializer(instance).data
            changes = self.audit_logger._get_changes(new_data=changed_data, old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=instance,
                changes=changes
            )
            
            return True, "Project updated successfully.", ProjectDetailSerializer(instance).data
        except ValidationError:
            raise
        except Exception:
            raise

    @transaction.atomic
    def delete_project(self, project):
        """Delete a project"""
        try:
            # Check if there are works under this project
            works_count = project.works.count()
            if works_count > 0:
                return False, f"Cannot delete project. {works_count} work(s) are associated with this project."
            
            # Log before deletion
            self.audit_logger.log_action(
                request=self.request,
                action='DELETE',
                instance=project
            )
            
            project.delete()
            return True, "Project deleted successfully."
        except Exception:
            raise

    def get_project_statistics(self, project_code):
        """Get statistics for a specific project"""
        try:
            project = Project.objects.get(project_code=project_code)
            
            works = project.works.all()
            total_works = works.count()
            
            status_breakdown = {}
            for status, _ in ProjectWorks.PROJECT_WORK_STATUS_CHOICES:
                count = works.filter(project_work_status=status).count()
                status_breakdown[status] = count
            
            # Calculate completion percentage
            completed_count = status_breakdown.get('completed', 0) + status_breakdown.get('closed', 0)
            completion_percentage = (completed_count / total_works * 100) if total_works > 0 else 0
            
            return {
                'project_code': project_code,
                'project_name': project.project_name,
                'total_works': total_works,
                'status_breakdown': status_breakdown,
                'completion_percentage': round(completion_percentage, 2),
                'project_value': str(project.project_value)
            }
        except Project.DoesNotExist:
            raise ValidationError(f"Project with code {project_code} not found.")
        except Exception:
            raise