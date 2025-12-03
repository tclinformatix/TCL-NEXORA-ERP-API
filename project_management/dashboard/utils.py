from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q, Sum
from decimal import Decimal

from ..models import ProjectType, Project, ProjectWorks
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot
from ..serializers import (
    ProjectTypeListSerializer, ProjectTypeDetailSerializer,
    ProjectTypeCreateSerializer, ProjectTypeUpdateSerializer,
    ProjectListSerializer, ProjectDetailSerializer,
    ProjectCreateSerializer, ProjectUpdateSerializer,
    ProjectWorksListSerializer, ProjectWorksDetailSerializer,
    ProjectWorksCreateSerializer, ProjectWorksUpdateSerializer
)
from audit.mixins import AuditLogMixin

import logging
logger = logging.getLogger(__name__)

class DashboardUtils:
    """Utils for Dashboard operations"""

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
    
    def get_company_dashboard(self):
        """Get dashboard statistics for the company"""
        try:
            company = self._get_user_company()
            
            # Total projects
            total_projects = Project.objects.filter(project_type__company=company).count()
            
            # Total project value
            total_value = Project.objects.filter(
                project_type__company=company
            ).aggregate(total=Sum('project_value'))['total'] or Decimal('0')
            
            # Total works
            total_works = ProjectWorks.objects.filter(
                project__project_type__company=company
            ).count()
            
            # Works by status
            works_by_status = {}
            for status, label in ProjectWorks.PROJECT_WORK_STATUS_CHOICES:
                count = ProjectWorks.objects.filter(
                    project__project_type__company=company,
                    project_work_status=status
                ).count()
                works_by_status[status] = {
                    'label': label,
                    'count': count
                }
            
            # Project types count
            project_types_count = ProjectType.objects.filter(company=company).count()
            
            return {
                'total_projects': total_projects,
                'total_project_value': str(total_value),
                'total_works': total_works,
                'works_by_status': works_by_status,
                'project_types_count': project_types_count
            }
        except Exception:
            raise