from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from snapshot.models import CompanyModelSnapShot
from audit.mixins import AuditLogMixin
from audit.models import CRUDLog
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from django.utils.timezone import localtime
from system_manager.utils.pagination_utils import Pagination
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager
from ..models import ProjectSchedule
from ..serializers.project_schedule_serializer import (ProjectScheduleListSerializer)

import logging
logger = logging.getLogger(__name__)

class ProjectScheduleUtils:
    """Utils for Project Schedule operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def fetch_project_schedules(self,):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            
            user_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_companies,company_id)
            
            queryset = ProjectSchedule.objects.select_related('project','project__project_type').filter(project__project_type__company__id = company_id).order_by('-created_at')

            search = self.request.query_params.get('search',None)
            status = self.request.query_params.get('status','All')
            if search:
                search = search.strip()
                queryset = queryset.filter(Q(project__project_name__icontains = search) |
                                           Q(title__icontains = search))
            if status != 'All':
                queryset = queryset.filter(status = status)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer=ProjectScheduleListSerializer(page,many=True)
            data = paginator.get_paginated_response(serializer.data)
            return data
        
        except Exception:
            raise