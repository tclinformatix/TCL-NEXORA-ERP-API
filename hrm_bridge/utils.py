import logging

from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

# Every HRM workflow shares this one ContentType — this is the single check
# that routes get_main_status / post-approval / post-rejection / notification
# to the generic HRM path instead of ERP's per-model elif chains.
HRM_BRIDGE_APP_LABEL = 'hrm_bridge'
HRM_TASK_SNAPSHOT_MODEL = 'hrmtasksnapshot'

SIGNATORY_CALLBACK_ENDPOINT = 'sync_provider/signatory-callback/'


def is_hrm_bridge_content_type(content_type):
    return (
        content_type is not None
        and content_type.app_label == HRM_BRIDGE_APP_LABEL
        and content_type.model == HRM_TASK_SNAPSHOT_MODEL
    )


def approver_payload(employee):
    return {
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name,
    }


def notify_hrm(task_type_key, hrm_object_id, event, overall_status=None,
                pending_approvers=None, actor=None, comments=''):
    """
    Fire the generic signatory-state-change webhook back to HRM.

    HRM owns everything downstream of this call — updating the real record's
    status, running post-approval/post-rejection business logic, and sending
    notifications to ``pending_approvers`` — so ERP's responsibility ends at
    delivering this event. Never raises: a failed delivery is logged and left
    for HRM's own reconciliation to catch up on, same as every other
    HRM<->ERP sync path in this codebase.
    """
    payload = {
        'task_type': task_type_key,
        'hrm_object_id': hrm_object_id,
        'event': event,
        'overall_status': overall_status,
        'pending_approvers': pending_approvers or [],
        'actor': actor,
        'comments': comments,
    }
    try:
        response = HRMServiceClient().post(SIGNATORY_CALLBACK_ENDPOINT, payload)
        if response is None:
            logger.warning(
                "HRM signatory callback not delivered for %s:%s (%s)",
                task_type_key, hrm_object_id, event,
            )
    except Exception:
        logger.exception(
            "HRM signatory callback failed for %s:%s (%s)",
            task_type_key, hrm_object_id, event,
        )
