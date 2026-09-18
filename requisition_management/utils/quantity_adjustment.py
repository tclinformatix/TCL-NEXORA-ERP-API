"""
Signatories adjusting line quantities while a requisition awaits approval.

  * Only while the requisition is SUBMITTED, and only by someone who can act on its approval
    now — the current pending signatory, a last-layer signatory (the same rule vouchers and
    BOQ budgets use for signatory edits), or a signatory of a can_override layer while a layer
    below theirs is still pending. A superuser may too.
  * A quantity can be lowered, never raised above what the requester asked for in this round,
    and never to zero (rejecting the requisition is how a whole request is refused).
  * A reason is required. Each change is logged (RequisitionLineQuantityAdjustment + audit),
    and the requester is notified.

requisition_quantity itself carries the approved figure, so budget commitment, raising for PO,
material issue and PO quantity ceilings all follow it without knowing adjustments exist.
"""

import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction

from audit.mixins import AuditLogMixin
from project_management.budgeting_and_estimation.utils.utils import BudgetUtils
from requisition_management.models import (
    Requisition, RequisitionLineItem, RequisitionLineQuantityAdjustment,
)
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import ERPSignatoryApproval
from system_manager.utils.model_utils import ModelSettings

logger = logging.getLogger(__name__)

_STEP = Decimal(1).scaleb(-ModelSettings.DECIMAL_PLACES)


def _fmt(value):
    return f"{value.normalize():f}"


class RequisitionQuantityAdjustmentService:

    def __init__(self, request):
        self.request = request
        self.audit = AuditLogMixin()
        user = getattr(request, 'user', None)
        self.is_superuser = bool(getattr(user, 'is_superuser', False))
        employee_id = getattr(user, 'employee_id', None)
        self.employee = (
            EmployeeModelSnapshot.objects.filter(employee_id=employee_id).order_by('-created_at').first()
            if employee_id else None
        )

    # ── who may adjust ─────────────────────────────────────────────────────────
    def can_adjust(self, requisition):
        """(allowed, reason) for the requesting user on ``requisition``."""
        if requisition.requisition_status != 'SUBMITTED':
            return False, 'Quantities can only be adjusted while the requisition awaits approval.'
        if self.is_superuser:
            return True, None
        if self.employee is None:
            return False, 'Only a signatory of this requisition can adjust its quantities.'
        content_type = ContentType.objects.get_for_model(Requisition)
        if ERPSignatoryApproval.can_employee_action_now(self.employee, requisition, allow_time=False)[0]:
            return True, None
        if ERPSignatoryApproval._is_last_layer_signatory(self.employee, content_type, str(requisition.pk)):
            return True, None
        if self._has_override_reach(requisition, content_type):
            return True, None
        return False, 'Only the signatory whose approval is pending can adjust quantities.'

    def _has_override_reach(self, requisition, content_type):
        """
        A signatory in a layer marked can_override (engine.allow_roles_to_override) may act on
        pending layers below their own before it is their turn - the same reach
        ERPSignatoryApproval.can_be_actioned_by grants for approving. can_employee_action_now
        only looks at the employee's own rows, so it never reports this.
        """
        own_override_rows = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(requisition.pk),
            role_approvers__employee_id=self.employee.employee_id,
            layer__can_override=True,
            layer__engine__allow_roles_to_override=True,
        ).values_list('sequence', flat=True)
        highest = max(own_override_rows, default=None)
        if highest is None:
            return False
        return ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(requisition.pk),
            sequence__lt=highest,
            status='Pending',
        ).exists()

    @staticmethod
    def _current_round(requisition):
        content_type = ContentType.objects.get_for_model(Requisition)
        row = (ERPSignatoryApproval.objects
               .filter(task_content_type=content_type, task_object_id=str(requisition.pk))
               .values_list('submission_round', flat=True).first())
        return row or 1

    # ── the adjustment ─────────────────────────────────────────────────────────
    def adjust(self, requisition, lines, reason):
        """
        ``lines``: [{'line_id', 'quantity'}]. All or nothing.
        Returns (adjustments, warnings).
        """
        reason = (reason or '').strip()
        if not reason:
            raise ValidationError('Give a reason for adjusting the quantities.')
        if not isinstance(lines, (list, tuple)) or not lines:
            raise ValidationError('Choose at least one line to adjust.')

        with transaction.atomic():
            # Serialise against approval actions and other adjusters on the same requisition.
            requisition = Requisition.objects.select_for_update().get(pk=requisition.pk)
            allowed, why = self.can_adjust(requisition)
            if not allowed:
                raise ValidationError(why)

            by_id = {str(l.pk): l for l in requisition.line_items.select_related('requisition_item')}
            seen, changes = set(), []
            for idx, row in enumerate(lines, start=1):
                line_id = str((row or {}).get('line_id') or '')
                line = by_id.get(line_id)
                if line is None:
                    raise ValidationError(f'Row {idx}: not a line of this requisition.')
                if line_id in seen:
                    raise ValidationError(f'Line {line.line_no} is listed twice.')
                seen.add(line_id)
                try:
                    quantity = Decimal(str(row.get('quantity'))).quantize(_STEP, rounding=ROUND_HALF_UP)
                except (InvalidOperation, TypeError, ValueError):
                    raise ValidationError(f'Line {line.line_no}: quantity must be a number.')
                requested = line.requested_quantity if line.requested_quantity is not None else line.requisition_quantity
                item = getattr(line.requisition_item, 'name', f'line {line.line_no}')
                if quantity <= 0:
                    raise ValidationError(
                        f'Line {line.line_no} ({item}): quantity must be greater than zero. '
                        'To refuse the whole request, reject the requisition.')
                if quantity > requested:
                    raise ValidationError(
                        f'Line {line.line_no} ({item}): {_fmt(quantity)} is more than the '
                        f'{_fmt(requested)} requested. A signatory can reduce a quantity, not raise it.')
                if quantity != line.requisition_quantity:
                    changes.append((line, requested, quantity))

            if not changes:
                raise ValidationError('No quantity was changed.')

            submission_round = self._current_round(requisition)
            actor_name = getattr(self.employee, 'employee_full_name', '') or (
                'Superuser' if self.is_superuser else '')
            adjustments, warnings = [], []
            for line, requested, quantity in changes:
                previous = line.requisition_quantity
                line.requested_quantity = requested
                line.requisition_quantity = quantity
                line.save()  # recomputes line total, fulfilment statuses and requisition total
                BudgetUtils.update_line_item_budget_snapshot(line)
                line.save(update_fields=[
                    'total_committed_quantity_on_requisition_date', 'remaining_quantity_on_requisition_date'])

                adjustments.append(RequisitionLineQuantityAdjustment.objects.create(
                    requisition=requisition, line_item=line, submission_round=submission_round,
                    requested_quantity=requested, previous_quantity=previous, new_quantity=quantity,
                    reason=reason, adjusted_by=self.employee, adjusted_by_name=actor_name,
                ))
                self.audit.log_action(
                    request=self.request, action='UPDATE', instance=line,
                    changes={'requisition_quantity': {'old': str(previous), 'new': str(quantity)}},
                    operation='Quantity adjusted by signatory', additional_context={'reason': reason},
                )
                budget = BudgetUtils.check_budget_for_requisition_item(line)
                if budget.get('warning'):
                    warnings.append({'type': 'BUDGET_WARNING', 'line_id': str(line.pk), 'message': budget['warning']})

            summary = '; '.join(
                f"line {l.line_no}: {_fmt(prev)} → {_fmt(new)}"
                for (l, _, new), prev in zip(changes, (a.previous_quantity for a in adjustments)))
            transaction.on_commit(lambda: self._notify(requisition, actor_name, summary, reason))

        return adjustments, warnings

    @staticmethod
    def _notify(requisition, actor_name, summary, reason):
        from requisition_management.utils.requisition_utils import RequisitionUtils
        try:
            RequisitionUtils._notify_submitter(
                requisition,
                f"Quantities adjusted on {requisition.requisition_no}",
                f"{actor_name or 'A signatory'} adjusted {summary}. Reason: {reason}",
            )
        except Exception as e:  # a notification must never undo an approval step
            logger.warning('Quantity adjustment notification failed for %s: %s', requisition.requisition_no, e)
