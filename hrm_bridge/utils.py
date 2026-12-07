import logging
import time

from django.db import transaction

from sync_consumer.utils import HRMServiceClient

logger = logging.getLogger(__name__)

# Every HRM workflow shares this one ContentType — this is the single check
# that routes get_main_status / post-approval / post-rejection / notification
# to the generic HRM path instead of ERP's per-model elif chains.
HRM_BRIDGE_APP_LABEL = 'hrm_bridge'
HRM_TASK_SNAPSHOT_MODEL = 'hrmtasksnapshot'

SIGNATORY_CALLBACK_ENDPOINT = 'sync_provider/signatory-callback/'

APPROVAL_PRECHECK_ENDPOINT = 'sync_provider/signatory-approval-precheck/'
REJECTION_PRECHECK_ENDPOINT = 'sync_provider/signatory-rejection-precheck/'

#: Seconds to wait for HRM's answer before going ahead anyway. The approver is waiting on it.
APPROVAL_PRECHECK_TIMEOUT = 5

#: Attempts to deliver one signatory callback, and the pause before each retry. Kept
#: short: the caller is an approve/reject request holding its transaction open.
CALLBACK_ATTEMPTS = 3
CALLBACK_RETRY_DELAYS = (1, 2)


def is_hrm_bridge_content_type(content_type):
    return (
        content_type is not None
        and content_type.app_label == HRM_BRIDGE_APP_LABEL
        and content_type.model == HRM_TASK_SNAPSHOT_MODEL
    )


def hrm_approval_refusal(snapshot):
    """
    HRM's reason for refusing an approval of ``snapshot`` right now, or None.

    HRM owns the business record, so only it knows that, say, a salary advance's period has
    already been paid. Asked before the approval is written so the approver gets the error.
    Fails open: an HRM that cannot be reached returns None and the approval proceeds, as it
    did before this check existed — HRM's own guards on what happens next still apply.
    """
    return _hrm_refusal(snapshot, APPROVAL_PRECHECK_ENDPOINT, 'approval')


def hrm_rejection_refusal(snapshot):
    """
    HRM's reason for refusing a rejection of ``snapshot`` right now, or None -- e.g. a salary
    increment already applied, whose rejection HRM would ignore. Fails open in the same way.
    """
    return _hrm_refusal(snapshot, REJECTION_PRECHECK_ENDPOINT, 'rejection')


def _hrm_refusal(snapshot, endpoint, decision):
    response = HRMServiceClient().post(
        endpoint,
        {'task_type': snapshot.task_type.key, 'hrm_object_id': snapshot.hrm_object_id},
        timeout=APPROVAL_PRECHECK_TIMEOUT,
    )
    if response is None:
        logger.warning(
            "HRM %s precheck unavailable for %s:%s; going ahead without it.",
            decision, snapshot.task_type.key, snapshot.hrm_object_id,
        )
        return None
    try:
        body = response.json()
    except ValueError:
        return None
    if body.get('allowed', True):
        return None
    return body.get('reason') or f'HRM refused this {decision}.'


def approver_payload(employee):
    return {
        'employee_id': employee.employee_id,
        'name': employee.employee_full_name,
    }


def mark_snapshot_status(snapshot_pk, status):
    """
    Record the status ERP itself has just decided for an HRM task.

    ``get_main_status`` reads this field for every HRM task, and nothing wrote it after
    create-approvals set ``pending`` — so a resolved chain still read as pending and the
    "Already approved, cannot approve now" guard never fired for HRM work.
    """
    from django.utils import timezone

    from .models import HRMTaskSnapshot

    HRMTaskSnapshot.objects.filter(pk=snapshot_pk).update(
        status=status, last_synced_at=timezone.now(),
    )


def _actor_of(approval):
    if approval.action_by_employee_id:
        return approval.action_by_employee_id
    return approval.action_by.employee_id if approval.action_by_id else None


def chain_outcome(snapshot):
    """
    Where the current approval round for ``snapshot`` stands: ``(overall_status, actor)``.

    ``overall_status`` is ``'Approved'``, ``'Rejected'`` or ``'Pending'``, the same words
    ``notify_hrm`` sends; ``actor`` is the employee_id behind the deciding action, or None.

    Read from the layer rows rather than the snapshot's status, because this is what
    decides whether HRM missed a decision — the snapshot is the thing that was not kept
    current. A rejection counts only if it is the most recent action: a rejected layer
    can be re-approved, and a last-layer override approves over it.
    """
    from django.contrib.contenttypes.models import ContentType

    from system_manager.signatory_layer.models import ERPSignatoryApproval

    from .models import HRMTaskSnapshot

    approvals = list(
        ERPSignatoryApproval.objects.filter(
            task_content_type=ContentType.objects.get_for_model(HRMTaskSnapshot),
            task_object_id=str(snapshot.pk),
        ).select_related('action_by').order_by('sequence', 'pk')
    )
    if not approvals:
        return 'Pending', None

    acted = [approval for approval in approvals if approval.action_at]
    latest = max(acted, key=lambda approval: approval.action_at) if acted else None
    if latest is not None and latest.status == 'Rejected':
        return 'Rejected', _actor_of(latest)

    last_sequence = approvals[-1].sequence
    last_layer = [approval for approval in approvals if approval.sequence == last_sequence]
    if (all(approval.status in ('Approved', 'Overridden') for approval in approvals)
            or all(approval.status == 'Approved' for approval in last_layer)):
        return 'Approved', _actor_of(latest) if latest is not None else None
    return 'Pending', None


def notify_hrm(task_type_key, hrm_object_id, event, overall_status=None,
                pending_approvers=None, actor=None, comments=''):
    """
    Fire the generic signatory-state-change webhook back to HRM.

    HRM owns everything downstream of this call — updating the real record's
    status, running post-approval/post-rejection business logic, and sending
    notifications to ``pending_approvers`` — so ERP's responsibility ends at
    delivering this event.

    Retried a few times, because a single failed delivery used to be final: the decision
    stood in ERP and the HRM record stayed pending with nothing left to move it. Repeating
    a delivery is safe — HRM's handlers lock the record and ignore a decision it has
    already applied. If every attempt fails, HRM's ``reconcile_signatory_states`` command
    finds and applies the decision from the layer rows.

    Inside a transaction (approve/reject are atomic), delivery waits for the commit:
    holding the transaction — and its row locks and DB connection — open across up to
    three HTTP attempts starved the database, and HRM's handler read ERP state that
    was not committed yet. A rolled-back decision is then never announced.

    Never raises. Returns whether HRM acknowledged the event, or True once delivery
    has been scheduled for commit.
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
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(lambda: _deliver_callback(payload))
        return True
    return _deliver_callback(payload)


def _deliver_callback(payload):
    task_type_key = payload['task_type']
    hrm_object_id = payload['hrm_object_id']
    event = payload['event']
    for attempt in range(1, CALLBACK_ATTEMPTS + 1):
        try:
            if HRMServiceClient().post(SIGNATORY_CALLBACK_ENDPOINT, payload) is not None:
                return True
        except Exception:
            logger.exception(
                "HRM signatory callback raised for %s:%s (%s), attempt %s",
                task_type_key, hrm_object_id, event, attempt,
            )
        if attempt < CALLBACK_ATTEMPTS:
            time.sleep(CALLBACK_RETRY_DELAYS[attempt - 1])

    logger.error(
        "HRM signatory callback not delivered for %s:%s (%s) after %s attempts. "
        "Run `manage.py reconcile_signatory_states` on HRM to apply it.",
        task_type_key, hrm_object_id, event, CALLBACK_ATTEMPTS,
    )
    return False
