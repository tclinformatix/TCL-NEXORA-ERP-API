from  authentication.service_client import webhook_handler
from snapshot.models import EmployeeModelSnapshot
import logging

logger = logging.getLogger(__name__)

@webhook_handler('employee.created')
def handle_employee_department_or_designation_changed(data, source_service):
    """
    data = {
        employee_id,
        new_designation_id,
        new_designation_title,
        new_department_id,
        new_department_name
    }
    """
    try:
        logger.info(
            f"Employee Department/Designation update received from {source_service}: {data}"
        )

        employee_id = data['employee_id']
        employee = EmployeeModelSnapshot.objects.get(employee_id=employee_id)
        employee.employee_department_id = data['new_department_id']
        employee.employee_department_name = data['new_department_name']

        employee.employee_designation_id = data['new_designation_id']
        employee.employee_designation_title = data['new_designation_title']
        employee.save()
    except Exception:
        logger.error(f"Error receving signalfor employee department/designation update from {source_service}")
        raise