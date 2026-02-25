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
from system_manager.utils import Pagination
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

    def _get_user_company(self):
        """Get the user's company from request"""
        try:
            user_data = self.user_handler.prepare_user_data(user=self.request.user)
            company = user_data.get('user_company')
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def fetch_project_schedules(self,):
        try:
            # TODO: May have to change the way fetching user companies. Prefer to fetch as list
            # inorder to check permission
            company = self._get_user_company()
            queryset = ProjectSchedule.objects.select_related('project','project__project_type').filter(project__project_type__company = company).order_by('-created_at')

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