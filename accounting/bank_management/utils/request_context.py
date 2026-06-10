"""Small request-scoped helpers shared by bank/treasury services."""

from authentication.user_handler import UserHandler
from snapshot.models import EmployeeModelSnapshot
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils


def get_acting_employee(request):
    """Resolve the EmployeeModelSnapshot acting on this request, or None."""
    try:
        user_data = UserHandler(request).prepare_user_data(request.user)
        employee_id = user_data.get('user_id')
        if employee_id:
            return EmployeeModelSnapshot.objects.filter(
                employee_id=employee_id
            ).order_by('-created_at').first()
    except Exception:
        pass
    return None


def get_user_display_name(request):
    try:
        return str(UserHandler.get_user_display_name(request.user) or 'System')
    except Exception:
        return 'System'


def get_user_company(request):
    """Return the acting user's company (or None for superusers)."""
    try:
        company, _companies = UserAccessServiceUtils(request).get_user_company()
        return company
    except Exception:
        return None
