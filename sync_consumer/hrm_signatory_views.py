"""
Service-authenticated endpoints HRM calls to drive the ERP signatory engine
for any HRM workflow (salary advance today, whatever comes next) — the engine
itself is untouched; these are thin wrappers that resolve the acting employee
from ``employee_id`` (there's no ERP user session on a service call) and the
task from ``(task_type, hrm_object_id)`` instead of an ERP-native pk.
"""

import logging
import uuid

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status as STATUS
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
from hrm_bridge.models import HRMTaskSnapshot, HRMTaskType
from hrm_bridge.utils import chain_outcome, mark_snapshot_status
from system_manager.signatory_layer.models import ERPSignatoryEngine, ERPSignatoryApproval
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from system_manager.serializers.signatory_layer.erp_signatory_approval_serializer import (
    ERPSignatoryApprovalListSerializer,
)

from .authentication import ServiceAuthentication
from sync_consumer.authentication import IsVerifiedService

logger = logging.getLogger(__name__)


class _FakeUser:
    """Stand-in for request.user — service calls have no ERP user session,
    so callers pass the acting employee's id directly instead."""

    def __init__(self, employee_id):
        self.employee_id = employee_id
        self.is_superuser = False


class _FakeRequest:
    def __init__(self, employee_id):
        self.user = _FakeUser(employee_id)


def _get_snapshot(data):
    task_type_key = data.get('task_type')
    hrm_object_id = data.get('hrm_object_id')
    if not task_type_key or hrm_object_id is None:
        raise DjangoValidationError("'task_type' and 'hrm_object_id' are required.")
    snapshot = HRMTaskSnapshot.objects.filter(
        task_type__key=task_type_key, hrm_object_id=str(hrm_object_id)
    ).first()
    if not snapshot:
        raise DjangoValidationError(
            f"No HRM task snapshot found for {task_type_key}:{hrm_object_id}. "
            "Has it been synced to ERP yet?"
        )
    return snapshot


def _get_employee(employee_id):
    if not employee_id:
        raise DjangoValidationError("'employee_id' is required.")
    employee = EmployeeModelSnapshot.objects.filter(employee_id=employee_id).first()
    if not employee:
        raise DjangoValidationError(f"No employee snapshot found for employee_id={employee_id}.")
    return employee


def _resolve_task(data):
    """
    Resolve (content_type, task_instance) from task_content_type_id +
    task_object_id — the same generic identifier pair override-approve/
    override-reject/reset already use, works for any ERP content type.
    """
    task_content_type_id = data.get('task_content_type_id')
    task_object_id = data.get('task_object_id')
    task_type = data.get('task_type')
    if not task_content_type_id or not task_object_id or not task_type:
        raise DjangoValidationError("'task_content_type_id' and 'task_object_id' and task_type are required.")
    try:
        content_type = ContentType.objects.get(id=task_content_type_id)
    except ContentType.DoesNotExist:
        raise DjangoValidationError(f"No content type found with id={task_content_type_id}.")
    task_model = content_type.model_class()
    try:
        task = task_model.objects.get(hrm_object_id=task_object_id,task_type__key=task_type)
    except task_model.DoesNotExist:
        raise DjangoValidationError(f"No {content_type.model} found with pk={task_object_id}.")
    if hasattr(task, 'task_type_id') and task.task_type.key != task_type:
        raise DjangoValidationError(
            f"Task type mismatch: expected '{task_type}', found '{task.task_type.key}' for pk={task_object_id}."
        )
    return content_type, task


def _register_task_type(key):
    """The HRM workflow's task type, created the first time HRM submits one."""
    task_type, _ = HRMTaskType.objects.get_or_create(
        key=key, defaults={'label': key.replace('_', ' ').title()},
    )
    return task_type


def _get_or_create_snapshot(data):
    """
    Create-or-update the HRMTaskSnapshot synchronously from this same
    request, instead of requiring it to already exist. The async hrm_task
    push (sync_provider's outbox -> ERP webhook, see upsert_hrm_task in
    sync_consumer/services.py) delivers eventually and is fine for later
    status updates, but create-approvals/import-approvals can't depend on
    that having landed first — this is the one guaranteed to be synchronous,
    so it owns creating the snapshot the approval chain is built on top of.
    """
    task_type_key = data.get('task_type')
    hrm_object_id = data.get('hrm_object_id')
    if not task_type_key or hrm_object_id is None:
        raise DjangoValidationError("'task_type' and 'hrm_object_id' are required.")

    task_type = _register_task_type(task_type_key)

    company_ref = data.get('company_id')
    company = None
    if company_ref:
        company = CompanyModelSnapShot.objects.filter(
            reference_id=str(company_ref), reference_source='hrm'
        ).first()
    if not company:
        raise DjangoValidationError(
            f"No company snapshot found for company_id={company_ref}. "
            "Has the company synced to ERP yet?"
        )

    submitter = None
    if data.get('submitter_employee_id'):
        submitter = EmployeeModelSnapshot.objects.filter(
            employee_id=data['submitter_employee_id']
        ).first()

    snapshot, _ = HRMTaskSnapshot.objects.update_or_create(
        task_type=task_type,
        hrm_object_id=str(hrm_object_id),
        defaults={
            'company': company,
            'submitter': submitter,
            'status': data.get('status') or 'pending',
            'payload': data.get('payload') or {},
        },
    )
    return snapshot


def _archive_stale_chain(data):
    """
    Move a chain left under this (task_type, hrm_object_id) out of the way of a new one.

    HRM asks for this when it submits a record it holds locked as a draft, so the chain
    found belongs to an earlier record that had the same id, or to a submit HRM rolled
    back. It is kept, not deleted: decisions on it are approval history. Its rows leave
    the current round, which is what keeps the renamed id out of the lists HRM reads.
    """
    snapshot = HRMTaskSnapshot.objects.select_for_update().filter(
        task_type__key=data.get('task_type'), hrm_object_id=str(data.get('hrm_object_id')),
    ).first()
    if snapshot is None:
        return
    approvals = ERPSignatoryApproval.all_objects.filter(
        task_content_type=ContentType.objects.get_for_model(HRMTaskSnapshot),
        task_object_id=str(snapshot.pk),
    )
    if not approvals.exists():
        return

    original_id = snapshot.hrm_object_id
    approvals.update(is_current_round=False)
    snapshot.hrm_object_id = f'stale-{uuid.uuid4().hex}'
    snapshot.payload = {
        **(snapshot.payload or {}),
        'archived_hrm_object_id': original_id, 'archived_status': snapshot.status,
    }
    snapshot.status = 'cancelled'
    snapshot.save(update_fields=['hrm_object_id', 'payload', 'status', 'last_synced_at'])
    logger.warning(
        "Archived stale approval chain for %s:%s (company %s) as snapshot %s.",
        data.get('task_type'), original_id, snapshot.company_id, snapshot.pk,
    )


@method_decorator(csrf_exempt, name='dispatch')
class HRMSignatoryBaseView(APIView):
    authentication_classes = [ServiceAuthentication]
    # HMAC service auth is the security control here — see WebhookReceiverView.
    permission_classes = [IsVerifiedService]

    def _error(self, e, code=STATUS.HTTP_400_BAD_REQUEST):
        """Turn an exception into an error Response — and undo whatever it half-did.

        Every write handler here is ``@transaction.atomic`` and catches its own exceptions
        *inside* that block. Returning a Response from there means nothing propagates out
        of the atomic function, so Django commits: a call that failed keeps whatever rows
        it managed to write before raising.

        That is how a payroll run came to be finalized against a truncated approval chain.
        create-approvals built layers 1-6, raised on a resigned signatory in layer 7, and
        committed those six rows anyway. The next submission found "approvals already
        exist", took the reset path, and ``reset_all_approvals`` cloned the rows it found —
        it reads the existing round, not the engine — so layers 7 and 8 were dropped for
        good, and ``get_task_status`` then judged the task complete once the surviving six
        had signed. The last layer is the one that cannot be overridden, so the effect was
        an approval chain that skipped its final authority.

        Marking the transaction for rollback here fixes all six handlers at once, since
        they all report failure through this one method. Guarded, because the read-only
        handlers call it too and are not wrapped in a transaction.
        """
        if transaction.get_connection().in_atomic_block:
            transaction.set_rollback(True)
        message = e.messages[0] if hasattr(e, 'messages') and e.messages else str(e)
        return Response({'success': False, 'error': message}, status=code)


class _RegistersTaskType:
    """
    Register a new workflow's task type before the handler's transaction opens.

    An engine can only be configured for a task type that exists, and the first submission
    of a new workflow always fails for want of an engine. Registered inside the handler,
    the task type went with that failure's rollback, so it never reached the engine picker.
    """

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)  # authenticates the caller
        key = request.data.get('task_type')
        if key and isinstance(key, str):
            _register_task_type(key)


class HRMSignatoryCreateApprovalsView(_RegistersTaskType, HRMSignatoryBaseView):
    """
    POST {
        task_type, hrm_object_id,
        submitter_employee_id?, auto_approve_by_submitter?,
        line_manager_employee_ids?: [str, ...],
        department_head_employee_ids?: [str, ...],
        project_manager_employee_ids?: [str, ...],
        replace_stale?: bool
    }

    replace_stale archives a chain already held under this id instead of refusing — see
    _archive_stale_chain.

    line_manager_employee_ids / department_head_employee_ids /
    project_manager_employee_ids let HRM supply who it resolved as the
    current line manager(s) / department head(s) / project manager(s) for
    this task (something the engine can't compute itself) — only used if the
    engine has allow_line_manager_first_signatory / allow_department_head_
    first_signatory / allow_project_manager_first_signatory enabled
    respectively. For HRM tasks, create_approvals_for_task places the
    project manager layer after department head (unlike native ERP
    task_types, where it runs first).
    """

    @staticmethod
    def _resolve_employees(employee_ids):
        return [
            e for e in (
                EmployeeModelSnapshot.objects.filter(employee_id=eid).first()
                for eid in (employee_ids or [])
            ) if e is not None
        ]

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            if data.get('replace_stale') is True:
                _archive_stale_chain(data)
            snapshot = _get_or_create_snapshot(data)
            content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)

            engine = ERPSignatoryEngine.objects.filter(
                company=snapshot.company,
                task_content_type=content_type,
                task_type=snapshot.task_type,
                location__isnull=True,
                is_active=True,
            ).first()
            if not engine:
                raise DjangoValidationError(
                    f"No active signatory engine configured for '{snapshot.task_type.key}' "
                    f"at company {snapshot.company_id}."
                )

            if ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(snapshot.pk)
            ).exists():
                raise DjangoValidationError("Approvals already exist for this task.")

            context = {}
            auto_approve_by_submitter = bool(data.get('auto_approve_by_submitter', False))
            if auto_approve_by_submitter or data.get('submitter_employee_id'):
                context['submitter'] = _get_employee(data.get('submitter_employee_id'))

            if data.get('line_manager_employee_ids'):
                context['line_managers'] = self._resolve_employees(data.get('line_manager_employee_ids'))
            if data.get('department_head_employee_ids'):
                context['department_heads'] = self._resolve_employees(data.get('department_head_employee_ids'))
            if data.get('project_manager_employee_ids'):
                context['project_managers'] = self._resolve_employees(data.get('project_manager_employee_ids'))

            approvals = ERPSignatoryApproval.create_approvals_for_task(
                snapshot, engine, context, auto_approve_by_submitter=auto_approve_by_submitter
            )
            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(approvals, many=True).data},
                status=STATUS.HTTP_201_CREATED,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM create-approvals failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryApproveView(HRMSignatoryBaseView):
    """
    POST {approval_pk, employee_id, comments?}

    Mirrors ERP's own native signatory-layer-approval/<pk>/approve/ endpoint
    — the caller already knows exactly which ERPSignatoryApproval row to act
    on (e.g. from an earlier signatory-details call), so there's no
    task/employee resolution here, just employee_id since a service call has
    no ERP user session to pull it from.
    """

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            approval_pk = data.get('approval_pk')
            if not approval_pk:
                raise DjangoValidationError("'approval_pk' is required.")
            try:
                approval = ERPSignatoryApproval.objects.get(pk=approval_pk)
            except ERPSignatoryApproval.DoesNotExist:
                raise DjangoValidationError(f"No approval found with pk={approval_pk}.")

            employee = _get_employee(data.get('employee_id'))
            approval.approve(employee, data.get('comments', ''))
            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(approval).data},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM approve failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryRejectView(HRMSignatoryBaseView):
    """POST {approval_pk, employee_id, comments?} — see HRMSignatoryApproveView."""

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            approval_pk = data.get('approval_pk')
            if not approval_pk:
                raise DjangoValidationError("'approval_pk' is required.")
            try:
                approval = ERPSignatoryApproval.objects.get(pk=approval_pk)
            except ERPSignatoryApproval.DoesNotExist:
                raise DjangoValidationError(f"No approval found with pk={approval_pk}.")

            employee = _get_employee(data.get('employee_id'))
            approval.reject(employee, data.get('comments', ''))
            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(approval).data},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM reject failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryOverrideApproveView(HRMSignatoryBaseView):
    """
    POST {task_content_type_id, task_object_id, employee_id, comments?}

    Same shape as ERP's own native override-approve
    (ERPSignatoryApprovalUtils.override_approve) — task_content_type_id /
    task_object_id identify the task directly, generic to any ERP content
    type, not just the HRM bridge. employee_id is required here (unlike
    ERP's native endpoint, which reads it off request.user) since a service
    call has no ERP user session.
    """

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            _content_type, task = _resolve_task(data)
            employee = _get_employee(data.get('employee_id'))
            approval = ERPSignatoryApproval.override_approve(task, employee, data.get('comments', ''))
            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(approval).data},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM override-approve failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryOverrideRejectView(HRMSignatoryBaseView):
    """POST {task_content_type_id, task_object_id, employee_id, comments?} — see HRMSignatoryOverrideApproveView."""

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            _content_type, task = _resolve_task(data)
            employee = _get_employee(data.get('employee_id'))
            approval = ERPSignatoryApproval.override_reject(task, employee, data.get('comments', ''))
            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(approval).data},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM override-reject failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)

class HRMSignatoryResetApprovalsView(HRMSignatoryBaseView):
    """
    POST {task_type, hrm_object_id}

    For resubmission: starts a fresh approval round (ERPSignatoryApproval.
    reset_all_approvals) — the current round is marked historical
    (retrievable via signatory-history) and a new Pending round is created
    with the same layer/sequence/role_approver structure.

    Uses the same (task_type, hrm_object_id) identifiers as create-approvals/
    approve/reject — not task_content_type_id/task_object_id (those are
    ERP-internal ids you'd only have *after* a first create-approvals call;
    for a resubmit HRM already knows task_type + its own object id, same as
    at creation time).

    On success this fires the same "layer_advanced" notification callback
    create-approvals uses, so HRM's registered handler (on_layer_advanced)
    notifies the newly-pending approvers — no title/description needed here,
    that's the handler's job on the HRM side.
    """

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            snapshot = _get_snapshot(data)
            ok, message = ERPSignatoryApproval.reset_all_approvals(snapshot)
            if not ok:
                raise DjangoValidationError(message)
            # A fresh round is awaiting a decision again, whatever the last round ended as.
            # Left 'rejected' (or 'calculated', for a run reversed and re-finalized) the
            # new round's approvals would be judged against the old round's outcome.
            mark_snapshot_status(snapshot.pk, 'pending')
            ERPSignatoryApproval.notify_current_layer(snapshot, None, None, None)
            return Response({'success': True, 'message': message}, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM reset-approvals failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryCheckExistingLayersView(HRMSignatoryBaseView):
    """
    GET ?task_type=&hrm_object_id=

    {'success': True, 'exists': bool} — unlike other endpoints, a task with
    no snapshot/approvals yet is a normal answer here (exists=False), not an
    error. Meant for exactly the create-vs-reset branch on the HRM side:
    check this first, call create-approvals if False, reset-approvals if True.
    """

    def get(self, request):
        try:
            task_type_key = request.query_params.get('task_type')
            hrm_object_id = request.query_params.get('hrm_object_id')
            if not task_type_key or hrm_object_id is None:
                raise DjangoValidationError("'task_type' and 'hrm_object_id' are required.")

            snapshot = HRMTaskSnapshot.objects.filter(
                task_type__key=task_type_key, hrm_object_id=str(hrm_object_id)
            ).first()
            if not snapshot:
                return Response({'success': True, 'exists': False}, status=STATUS.HTTP_200_OK)

            content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)
            exists = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(snapshot.pk)
            ).exists()
            return Response({'success': True, 'exists': exists}, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM check-approvals failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryFinalSignatoriesView(HRMSignatoryBaseView):
    """
    GET ?task_type=&company_id=

    {'success': True, 'employee_ids': [str, ...], 'layer_name': str|None} — the
    signatories of the *last* layer of the company's active engine for
    ``task_type``: who signs last (the managing director, for salary advances).

    Read-only and task-independent: HRM asks this when it approves a request
    without running the chain (an emergency advance) and must still name the
    person whose authority the approval stands on. No engine configured is a
    normal answer (an empty list), not an error.
    """

    def get(self, request):
        try:
            task_type_key = request.query_params.get('task_type')
            company_ref = request.query_params.get('company_id')
            if not task_type_key or not company_ref:
                raise DjangoValidationError("'task_type' and 'company_id' are required.")

            empty = {'success': True, 'employee_ids': [], 'layer_name': None}
            company = CompanyModelSnapShot.objects.filter(
                reference_id=str(company_ref), reference_source='hrm'
            ).first()
            if not company:
                return Response(empty, status=STATUS.HTTP_200_OK)

            engine = ERPSignatoryEngine.objects.filter(
                company=company,
                task_content_type=ContentType.objects.get_for_model(HRMTaskSnapshot),
                task_type__key=task_type_key,
                location__isnull=True,
                is_active=True,
            ).first()
            layer = engine.layers.order_by('-layer_number', '-pk').first() if engine else None
            if not layer:
                return Response(empty, status=STATUS.HTTP_200_OK)

            employee_ids = list(
                layer.signatories.order_by('employee_id').values_list('employee_id', flat=True)
            )
            return Response(
                {'success': True, 'employee_ids': employee_ids, 'layer_name': layer.name or None},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM final-signatories failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


def _signatory_details_payload(snapshot, task_type, employee_id, all_false_param):
    """The signatory-details body for one task, shared by the single and bulk reads."""
    fake_request = _FakeRequest(employee_id) if employee_id else _FakeRequest(None)
    # Caller can force all can_approve/can_reject/can_override_* flags
    # to False explicitly (e.g. a read-only display context); falls
    # back to the old default of "no employee_id -> all false" when
    # not specified.
    if isinstance(all_false_param, bool):
        all_false = all_false_param
    elif all_false_param is not None:
        all_false = str(all_false_param).lower() == 'true'
    else:
        all_false = not employee_id
    if all_false and not employee_id:
        # A read-only look at the chain by a service — HRM's display pages,
        # reconcile_signatory_states — rather than by a signatory.
        # get_signatory_details refuses a caller with neither an employee
        # profile nor superuser, so every such read failed. As superuser it
        # lists the chain, and all_false still forces every can_* flag off,
        # so nothing is granted.
        fake_request.user.is_superuser = True
    details = ERPSignatoryApprovalUtils.get_signatory_details(
        fake_request, snapshot, all_false=all_false
    )
    content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)
    # Where the current round stands, read from the layer rows. HRM's
    # reconcile_signatory_states uses this to apply a decision whose
    # callback never arrived.
    overall_status, final_actor = chain_outcome(snapshot)
    return {
        'success': True,
        'overall_status': overall_status,
        'final_actor': final_actor,
        'snapshot_status': snapshot.status,
        # Same identifiers the override-approve/override-reject
        # endpoints expect as task_content_type_id/task_object_id
        # — included here so the caller never has to derive them
        # separately.
        'task_type':task_type,
        'task_content_type_id': content_type.id,
        'task_object_id': str(snapshot.hrm_object_id),
        'data': details,
    }


def _can_act_payload(snapshot, employee_id):
    """The can-employee-action body for one task, shared by the single and bulk reads."""
    employee = _get_employee(employee_id)
    can_action, message = ERPSignatoryApproval.can_employee_action_now(
        employee, snapshot, allow_time=True
    )
    # Last-layer signatories can always override-approve/override-reject
    # the whole task (see ERPSignatoryApproval.override_approve /
    # override_reject) regardless of engine.allow_roles_to_override and
    # regardless of whether earlier layers are still pending —
    # can_employee_action_now alone doesn't grant that (its override
    # branch is gated behind allow_roles_to_override), so without this
    # a last-layer signatory would be told "not your turn" even though
    # override_approve would succeed for them right now. Same pattern
    # already used by accounting/journal/serializers.py and
    # boq_budgeting_line_serializer.py for their own can-edit checks.
    if not can_action:
        content_type = ContentType.objects.get_for_model(snapshot)
        if ERPSignatoryApproval._is_last_layer_signatory(employee, content_type, str(snapshot.pk)):
            can_action = True
            message = "Authorized via last-layer override permission."
    return {'success': True, 'can_action': can_action, 'message': message}


class HRMSignatoryDetailsView(HRMSignatoryBaseView):
    """GET ?task_type=&hrm_object_id=&employee_id=&all_false="""

    def get(self, request):
        try:
            snapshot = _get_snapshot(request.query_params)
            return Response(
                _signatory_details_payload(
                    snapshot,
                    request.query_params.get('task_type'),
                    request.query_params.get('employee_id'),
                    request.query_params.get('all_false'),
                ),
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM signatory-details failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryHistoryView(HRMSignatoryBaseView):
    """GET ?task_type=&hrm_object_id="""

    def get(self, request):
        try:
            snapshot = _get_snapshot(request.query_params)
            history = ERPSignatoryApprovalUtils.get_signatory_history(request, snapshot)
            return Response(history, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM signatory-history failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryCanActView(HRMSignatoryBaseView):
    """GET ?task_type=&hrm_object_id=&employee_id="""

    def get(self, request):
        try:
            snapshot = _get_snapshot(request.query_params)
            return Response(
                _can_act_payload(snapshot, request.query_params.get('employee_id')),
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM can-employee-action failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryBulkView(HRMSignatoryBaseView):
    """
    POST {task_type, hrm_object_ids: [...], employee_id?, all_false?, include?}

    The signatory-details, signatory-history and can-employee-action reads for many
    records of one task_type in a single signed call. HRM's list serializers made two
    calls per row — each with its own auth, connection and snapshot lookup — so a page
    of loans or advances cost ERP dozens of requests.

    ``include`` picks any of ``details``, ``history``, ``can_action`` (default: details
    and history). Each part in ``results[hrm_object_id]`` is exactly the body the
    single endpoint returns, or ``{'success': False, 'error': ...}`` where that one
    would have failed — so one bad record never fails the rest.
    """
    MAX_OBJECTS = 200
    INCLUDABLE = ('details', 'history', 'can_action')

    def post(self, request):
        data = request.data
        task_type = data.get('task_type')
        hrm_object_ids = data.get('hrm_object_ids')
        if not task_type or not isinstance(hrm_object_ids, list) or not hrm_object_ids:
            return self._error(DjangoValidationError(
                "'task_type' and a non-empty 'hrm_object_ids' list are required."))
        if len(hrm_object_ids) > self.MAX_OBJECTS:
            return self._error(DjangoValidationError(
                f"At most {self.MAX_OBJECTS} hrm_object_ids per call."))
        include = [part for part in self.INCLUDABLE if part in (data.get('include') or ('details', 'history'))]
        if not include:
            return self._error(DjangoValidationError(
                f"'include' must name at least one of {', '.join(self.INCLUDABLE)}."))

        employee_id = data.get('employee_id')
        all_false = data.get('all_false')
        keys = list(dict.fromkeys(str(object_id) for object_id in hrm_object_ids))

        snapshots = {}
        for snapshot in (HRMTaskSnapshot.objects
                         .filter(task_type__key=task_type, hrm_object_id__in=keys)
                         .order_by('pk')):
            snapshots.setdefault(snapshot.hrm_object_id, snapshot)

        results = {}
        for key in keys:
            snapshot = snapshots.get(key)
            if snapshot is None:
                missing = {'success': False, 'error': (
                    f"No HRM task snapshot found for {task_type}:{key}. "
                    "Has it been synced to ERP yet?")}
                results[key] = {part: missing for part in include}
                continue
            entry = {}
            if 'details' in include:
                entry['details'] = self._part(
                    'details', key,
                    lambda: _signatory_details_payload(snapshot, task_type, employee_id, all_false))
            if 'history' in include:
                entry['history'] = self._part('history', key, lambda: self._history(request, snapshot))
            if 'can_action' in include:
                entry['can_action'] = self._part(
                    'can_action', key, lambda: _can_act_payload(snapshot, employee_id))
            results[key] = entry

        return Response({'success': True, 'results': results}, status=STATUS.HTTP_200_OK)

    @staticmethod
    def _history(request, snapshot):
        history = ERPSignatoryApprovalUtils.get_signatory_history(request, snapshot)
        return getattr(history, 'data', history)

    @staticmethod
    def _part(label, key, build):
        try:
            return build()
        except DjangoValidationError as e:
            message = e.messages[0] if getattr(e, 'messages', None) else str(e)
            return {'success': False, 'error': message}
        except Exception as e:
            logger.error("HRM signatory bulk %s failed for %s: %s", label, key, e, exc_info=True)
            return {'success': False, 'error': str(e)}


class HRMSignatoryEmployeeTasksView(HRMSignatoryBaseView):
    """
    GET ?task_type=&employee_id=&company_id=

    Bulk membership lookup: which HRM tasks of this task_type is the employee
    a signatory on, at any layer (any sequence, current round), regardless of
    whether it's currently their turn — as opposed to can-employee-action,
    which answers "can they act right now" for a single task. Exists so HRM
    list views can filter a whole queryset to "records I'm a signatory on"
    with one ERP call instead of one per candidate record.
    """

    def get(self, request):
        try:
            task_type_key = request.query_params.get('task_type')
            employee_id = request.query_params.get('employee_id')
            company_ref = request.query_params.get('company_id')
            if not task_type_key or not employee_id:
                raise DjangoValidationError("'task_type' and 'employee_id' are required.")

            snapshot_content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)

            snapshots = HRMTaskSnapshot.objects.filter(task_type__key=task_type_key)
            if company_ref:
                snapshots = snapshots.filter(company__reference_id=str(company_ref), company__reference_source='hrm')

            snapshots_by_id = {str(pk): hrm_object_id for pk, hrm_object_id in snapshots.values_list('pk', 'hrm_object_id')}

            approvals = ERPSignatoryApproval.objects.filter(
                task_content_type=snapshot_content_type,
                task_object_id__in=list(snapshots_by_id.keys()),
            ).filter(
                Q(role_approvers__employee_id=employee_id) |
                Q(approver_employee_id=employee_id)
            ).values_list('task_object_id', flat=True).distinct()

            hrm_object_ids = [snapshots_by_id[task_object_id] for task_object_id in approvals if task_object_id in snapshots_by_id]

            return Response(
                {'success': True, 'hrm_object_ids': hrm_object_ids},
                status=STATUS.HTTP_200_OK,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM signatory-employee-tasks failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryDeleteApprovalsView(HRMSignatoryBaseView):
    """
    POST {task_type, hrm_object_id}

    Called when the HRM record is being deleted — removes the approval chain
    and the HRMTaskSnapshot itself. Refuses (mirroring
    ERPSignatoryApproval.delete_all_approvals) if any layer has already been
    approved, since that's real approval history, not something to silently
    drop. If no snapshot exists at all, treated as already-deleted (success).
    """

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            task_type_key = data.get('task_type')
            hrm_object_id = data.get('hrm_object_id')
            if not task_type_key or hrm_object_id is None:
                raise DjangoValidationError("'task_type' and 'hrm_object_id' are required.")

            snapshot = HRMTaskSnapshot.objects.filter(
                task_type__key=task_type_key, hrm_object_id=str(hrm_object_id)
            ).first()
            if not snapshot:
                return Response({'success': True, 'message': 'Nothing to delete.'}, status=STATUS.HTTP_200_OK)

            ok, message = ERPSignatoryApproval.delete_all_approvals(snapshot)
            if not ok:
                raise DjangoValidationError(message)

            snapshot.delete()
            return Response({'success': True, 'message': message}, status=STATUS.HTTP_200_OK)
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM delete-approvals failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)


class HRMSignatoryImportApprovalsView(_RegistersTaskType, HRMSignatoryBaseView):
    """
    POST {
        task_type, hrm_object_id, company_id, submitter_employee_id?, status?, payload?,
        layers: [
            {
                "sequence": 1,
                "role_type": "line_manager" | "department_head" | "signatory" | ...,
                "approver_employee_ids": [str, ...],
                "status": "Pending" | "Approved" | "Rejected" | "Bypassed",
                "action_by_employee_id": str | null,
                "comments": str,
                "action_at": ISO datetime string | null
            },
            ...
        ]
    }

    One-time data-migration entry point: unlike create-approvals (which
    always builds a fresh Pending chain), this writes each layer's *actual*
    historical state directly — for backfilling pre-existing local approval
    records (e.g. HRM's own SalaryAdvanceSignatoryApprovalLayer table) into
    ERP without pretending they're all newly pending. Refuses if approvals
    already exist for the task, so it's safe to run repeatedly across a
    partially-imported dataset without double-importing any single task.
    """

    @transaction.atomic
    def post(self, request):
        try:
            data = request.data
            snapshot = _get_or_create_snapshot(data)
            content_type = ContentType.objects.get_for_model(HRMTaskSnapshot)

            if ERPSignatoryApproval.objects.filter(
                task_content_type=content_type, task_object_id=str(snapshot.pk)
            ).exists():
                raise DjangoValidationError("Approvals already exist for this task — not re-importing.")

            layers = data.get('layers') or []
            if not layers:
                raise DjangoValidationError("'layers' must be a non-empty list.")

            from django.utils.dateparse import parse_datetime

            created = []
            for layer in layers:
                sequence = layer.get('sequence')
                role_type = layer.get('role_type', 'signatory')
                layer_status = layer.get('status', 'Pending')
                approver_ids = layer.get('approver_employee_ids') or []
                if sequence is None or not approver_ids:
                    continue

                action_by = None
                if layer.get('action_by_employee_id'):
                    action_by = EmployeeModelSnapshot.objects.filter(
                        employee_id=layer['action_by_employee_id']
                    ).first()
                action_at = parse_datetime(layer['action_at']) if layer.get('action_at') else None

                for approver_id in approver_ids:
                    approver = EmployeeModelSnapshot.objects.filter(employee_id=approver_id).first()
                    if not approver:
                        continue
                    approval = ERPSignatoryApproval._make_approval_row(
                        content_type, snapshot, None, role_type, sequence, approver, status=layer_status
                    )
                    if action_by or action_at or layer.get('comments'):
                        approval.action_by = action_by
                        if action_by:
                            approval.action_by_employee_id = action_by.employee_id
                            approval.action_by_name = action_by.employee_full_name
                            approval.action_by_department = action_by.employee_department_name
                            approval.action_by_designation = action_by.employee_designation_title
                        approval.action_at = action_at
                        approval.comments = layer.get('comments', '')
                        approval.save()
                    created.append(approval)

            return Response(
                {'success': True, 'data': ERPSignatoryApprovalListSerializer(created, many=True).data},
                status=STATUS.HTTP_201_CREATED,
            )
        except DjangoValidationError as e:
            return self._error(e)
        except Exception as e:
            logger.error("HRM import-approvals failed: %s", e, exc_info=True)
            return self._error(e, STATUS.HTTP_500_INTERNAL_SERVER_ERROR)
