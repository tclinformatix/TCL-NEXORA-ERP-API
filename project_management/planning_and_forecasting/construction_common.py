"""
Shared request/company plumbing for the Phase 11 construction features
(contract, billing, site execution). Mirrors `_BaseBudgetUtils`: audit logging,
company scoping, project resolution, and the construction accounting config.
"""

from django.core.exceptions import ValidationError

from audit.mixins import AuditLogMixin
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.system_manager_utils import SystemManager

from snapshot.models import EmployeeModelSnapshot
from project_management.models import Project
from django.db.models import Q
from .common import assert_project_in_scope, user_locations_for


class _BaseConstructionUtils:
    """Shared request/company plumbing + construction helpers."""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.user_company, self.user_companies = self.user_access_service_utils.get_user_company()

    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _log(self, action, instance, **kwargs):
        self.audit_logger.log_action(request=self.request, action=action, instance=instance, **kwargs)

    def _changes(self, old, new):
        return self.audit_logger._get_changes(old_data=old, new_data=new)

    # ---- company / project resolution ----
    def _require_company(self, company_id):
        if not company_id:
            raise ValidationError("Company ID is required")
        SystemManager._check_user_company_permission(self.user_companies, company_id)

    def _project_company(self, project):
        return getattr(getattr(project, 'project_type', None), 'company', None)

    @property
    def _user_locations(self):
        """Caller's locations, resolved once per utils instance (None = system context)."""
        if not hasattr(self, '_user_locations_cache'):
            self._user_locations_cache = user_locations_for(self.request)
        return self._user_locations_cache

    def _check_project_access(self, project):
        assert_project_in_scope(project, self.user_companies, self._user_locations)

    def _resolve_project(self, ref):
        if not ref:
            raise ValidationError("project is required")
        project = (Project.objects.select_related('project_type__company')
                   .filter(Q(pk=ref) | Q(project_code=ref)).first())
        if not project:
            raise ValidationError(f"Project {ref} not found.")
        self._check_project_access(project)
        return project

    def _current_employee(self):
        """Acting employee snapshot (created_by attribution)."""
        emp_id = getattr(self.request.user, 'employee_id', None)
        if not emp_id:
            return None
        return EmployeeModelSnapshot.objects.filter(employee_id=emp_id).first()

    def _construction_config(self, company):
        """Fetch the company's ConstructionAccountingConfig (or None)."""
        from .models import ConstructionAccountingConfig
        return ConstructionAccountingConfig.objects.filter(company=company).first()