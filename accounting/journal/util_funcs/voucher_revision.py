"""
A signatory revising a voucher before approving it.

While a voucher is SUBMITTED (or RESUBMITTED) and waiting in its signatory chain, the
signatory whose approval is pending may correct it — header and lines — instead of
rejecting it back to the maker for a one-line fix.

  * **Who**: whoever can act on the approval now — the pending signatory, a signatory of an
    override layer while a layer below theirs is pending, or a superuser. Being on the last
    layer is not enough on its own: a revision restarts approvals, and letting someone far
    down the chain do that at any moment would let them rewrite what others are reviewing.
  * **What**: header (date, period, reference, narration) and lines (add, change, remove).
    A voucher raised by another system keeps its amounts: inventory documents
    (``is_locked_system_voucher``) and HRM payroll, loan and advance vouchers, whose amounts
    must keep matching the payroll records and the bank transactions and cheques made with
    them. On those only accounts, cost centres and descriptions can be corrected.
  * **All or nothing**: the revision is applied in one transaction and the whole voucher is
    re-validated (balanced, period open, COA context, sub-ledgers) before it commits.
  * **Approvals**: if anyone had already approved in the current round, a new round starts
    from layer 1 so every signatory approves what they are now signing; otherwise nothing
    resets. Either way the revision is logged, with a required reason.
"""

import logging
from decimal import Decimal, InvalidOperation

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.text import capfirst

from accounting.models import JournalEntry, JournalLine, JournalSequence
from accounting.payroll_accounting.utils.posting_support import (
    SOURCE_EMP_ADV_DISB, SOURCE_EMP_ADV_OPENING, SOURCE_EMP_LOAN_DISB,
    SOURCE_EMP_LOAN_OPENING, SOURCE_EMP_LOAN_SETTLE, SOURCE_PAYROLL_ACCRUAL,
    SOURCE_PAYROLL_DISB,
)
from audit.mixins import AuditLogMixin
from snapshot.models import EmployeeModelSnapshot
from system_manager.signatory_layer.models import ERPSignatoryApproval
from system_manager.utils.system_manager_utils import SystemManager

from ..posting_engine import PostingEngine
from .system_voucher_workflow import is_locked_system_voucher

logger = logging.getLogger(__name__)

REVISABLE_STATUSES = ('SUBMITTED', 'RESUBMITTED')

#: Vouchers HRM raises. Their amounts are HRM's payroll, loan and advance figures.
HRM_SOURCES = (
    SOURCE_PAYROLL_ACCRUAL, SOURCE_PAYROLL_DISB, SOURCE_EMP_LOAN_DISB, SOURCE_EMP_ADV_DISB,
    SOURCE_EMP_LOAN_OPENING, SOURCE_EMP_ADV_OPENING, SOURCE_EMP_LOAN_SETTLE,
)

#: Header fields a revision may change, as the payload names them → serializer field.
HEADER_FIELDS = {
    'date': 'date',
    'period_id': 'period',
    'reference': 'reference',
    'narration': 'narration',
}

ZERO = Decimal('0.00')


def amounts_locked(entry):
    """True when the voucher's amounts belong to the document or system that raised it."""
    if is_locked_system_voucher(entry):
        return True
    return bool(getattr(entry, 'is_system_generated', False)) and \
        (getattr(entry, 'system_source', '') or '') in HRM_SOURCES


def _current_approvals(entry):
    return ERPSignatoryApproval.objects.filter(
        task_content_type=ContentType.objects.get_for_model(JournalEntry), task_object_id=str(entry.pk))


def someone_approved(entry):
    """Has a signatory (not the submitter's own row) approved in the current round?"""
    return _current_approvals(entry).exclude(role_type='submitter').filter(status='Approved').exists()


def _money(value, label):
    try:
        return Decimal(str(value if value not in (None, '') else 0)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError):
        raise ValidationError(f"{label} must be a number.")


class VoucherRevisionService:

    def __init__(self, request):
        self.request = request
        self.audit = AuditLogMixin()
        self.posting_engine = PostingEngine()
        user = getattr(request, 'user', None)
        self.is_superuser = bool(getattr(user, 'is_superuser', False))
        employee_id = getattr(user, 'employee_id', None)
        self.employee = (
            EmployeeModelSnapshot.objects.filter(employee_id=employee_id).order_by('-created_at').first()
            if employee_id else None
        )

    # ── who may revise ────────────────────────────────────────────────────────
    def revision_rights(self, entry):
        """``(allowed, reason)`` for the requesting user on ``entry``."""
        if entry.status not in REVISABLE_STATUSES:
            return False, 'A voucher can only be revised while it awaits approval.'
        if not _current_approvals(entry).exists():
            return False, 'This voucher has no approval chain to revise it in.'
        if self.is_superuser:
            return True, None
        if self.employee is None:
            return False, 'Only the signatory whose approval is pending can revise this voucher.'
        if ERPSignatoryApproval.can_employee_action_now(self.employee, entry, allow_time=False)[0]:
            return True, None
        if ERPSignatoryApproval.has_override_reach(self.employee, entry):
            return True, None
        return False, 'Only the signatory whose approval is pending can revise this voucher.'

    # ── the revision ──────────────────────────────────────────────────────────
    def revise(self, entry, header=None, lines=None, reason=''):
        """
        Apply ``header`` (``{date, period_id, reference, narration}``) and ``lines`` to a
        submitted voucher. ``lines``: ``[{id?, account_id, cost_center_id, description,
        debit, credit, subsidiary_entity_id, delete?}]`` — with ``id`` a line is changed (or
        removed with ``delete``), without one it is added.

        Returns ``{'chain_restarted': bool, 'changes': [...]}``.
        """
        reason = (reason or '').strip()
        if not reason:
            raise ValidationError('Give a reason for revising the voucher.')
        header = header or {}
        lines = lines or []
        if not isinstance(lines, (list, tuple)):
            raise ValidationError('Lines must be a list.')
        if not header and not lines:
            raise ValidationError('Nothing to revise.')

        with transaction.atomic():
            # Serialise against approvals and other revisions of the same voucher.
            entry = JournalEntry.objects.select_for_update().get(pk=entry.pk)
            SystemManager._check_user_company_permission(
                self._user_companies(), entry.company_id)
            allowed, why = self.revision_rights(entry)
            if not allowed:
                raise ValidationError(why)

            locked = amounts_locked(entry)
            changes = []
            changes += self._apply_header(entry, header)
            changes += self._apply_lines(entry, lines, locked)
            if not changes:
                raise ValidationError('Nothing was changed.')

            entry.refresh_from_db()
            # Balanced, period open, COA context and sub-ledgers — the checks submission ran.
            self.posting_engine.post_entry(entry)

            chain_restarted = self._settle_approvals(entry, reason)
            self.audit.log_action(
                request=self.request, action='UPDATE', instance=entry,
                operation='Voucher revised before approval',
                changes={'reason': reason, 'changes': changes,
                         'chain_restarted': chain_restarted},
            )
        return {'chain_restarted': chain_restarted, 'changes': changes}

    def _user_companies(self):
        from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
        return UserAccessServiceUtils(self.request).get_user_company()[1]

    # ── header ────────────────────────────────────────────────────────────────
    def _apply_header(self, entry, header):
        from ..serializers import JournalEntryUpdateSerializer

        unknown = sorted(set(header) - set(HEADER_FIELDS))
        if unknown:
            raise ValidationError(f"These voucher fields cannot be revised: {', '.join(unknown)}.")
        data = {HEADER_FIELDS[key]: value for key, value in header.items()}
        before = {key: getattr(entry, field if field != 'period' else 'period_id')
                  for key, field in HEADER_FIELDS.items()}
        if not data:
            return []

        numbering_bucket = (entry.journal_id, JournalSequence.period_key(entry.date))
        serializer = JournalEntryUpdateSerializer(
            entry, data=data, partial=True,
            context={'request': self.request, 'revision': True})
        if not serializer.is_valid():
            raise ValidationError(self._first_error(serializer.errors))
        instance = serializer.save()
        # Moved to another month: renumbered there, as a draft is.
        if instance.doc_no and (
                instance.journal_id, JournalSequence.period_key(instance.date)) != numbering_bucket:
            instance.doc_no = JournalSequence.next_doc_no(instance.journal, instance.date)
            instance.save(update_fields=['doc_no'])

        changes = []
        for key, field in HEADER_FIELDS.items():
            after = getattr(instance, field if field != 'period' else 'period_id')
            if str(after or '') != str(before[key] or ''):
                changes.append({'field': key, 'from': str(before[key] or ''), 'to': str(after or '')})
        return changes

    # ── lines ─────────────────────────────────────────────────────────────────
    def _apply_lines(self, entry, lines, locked):
        existing = {str(line.pk): line for line in JournalLine.objects.filter(entry=entry)}
        removals, updates, additions = [], [], []
        for item in lines:
            if not isinstance(item, dict):
                raise ValidationError('Each line must be an object.')
            line_id = item.get('id')
            if line_id:
                line = existing.get(str(line_id))
                if line is None:
                    raise ValidationError(f"Line {line_id} is not a line of this voucher.")
                (removals if item.get('delete') else updates).append((line, item))
            elif not item.get('delete'):
                additions.append(item)

        if locked and (removals or additions):
            raise ValidationError(
                f"Lines cannot be added to or removed from voucher {entry.doc_no}: its amounts "
                f"come from the {entry.system_source} that raised it.")

        changes = []
        for line, _ in sorted(removals, key=lambda pair: pair[0].line_no):
            changes.append({'line': line.line_no, 'removed': True,
                            'debit': str(line.debit), 'credit': str(line.credit)})
            line.delete()
        if removals:
            JournalLine.renumber(entry)
            # Saving a line writes its line_no back, so pick up the new numbers first.
            for line, _ in updates:
                line.refresh_from_db(fields=['line_no'])
        for line, item in updates:
            changes += self._update_line(line, item, locked)
        for item in additions:
            changes.append(self._add_line(entry, item))
        return changes

    def _line_data(self, item):
        data = {}
        for key, field in (('account_id', 'account'), ('cost_center_id', 'cost_center'),
                           ('description', 'description'), ('subsidiary_entity_id', 'subsidiary_entity')):
            if key in item:
                data[field] = item[key] or None if field != 'description' else (item[key] or '')
        for key in ('debit', 'credit'):
            if key in item:
                data[key] = _money(item[key], key.capitalize())
        return data

    def _update_line(self, line, item, locked):
        from ..serializers import JournalLineUpdateSerializer

        data = self._line_data(item)
        if locked:
            for field in ('debit', 'credit'):
                if field in data and data[field] != (line.debit if field == 'debit' else line.credit):
                    raise ValidationError(
                        f"Line {line.line_no}: the {field} of a {line.entry.system_source} voucher "
                        "comes from the document that raised it and cannot be changed.")
            if 'subsidiary_entity' in data and \
                    str(data['subsidiary_entity'] or '') != str(line.subsidiary_entity_id or ''):
                raise ValidationError(
                    f"Line {line.line_no}: the sub-ledger tag of a {line.entry.system_source} "
                    "voucher cannot be changed.")

        before = {'account': line.account_id, 'cost_center': line.cost_center_id,
                  'description': line.description, 'debit': line.debit, 'credit': line.credit,
                  'subsidiary_entity': line.subsidiary_entity_id}
        serializer = JournalLineUpdateSerializer(
            line, data=data, partial=True, context={'request': self.request, 'revision': True})
        if not serializer.is_valid():
            raise ValidationError(f"Line {line.line_no}: {self._first_error(serializer.errors)}")
        line = serializer.save()
        after = {'account': line.account_id, 'cost_center': line.cost_center_id,
                 'description': line.description, 'debit': line.debit, 'credit': line.credit,
                 'subsidiary_entity': line.subsidiary_entity_id}
        return [
            {'line': line.line_no, 'field': field, 'from': str(before[field] or ''),
             'to': str(after[field] or '')}
            for field in before if str(before[field] or '') != str(after[field] or '')
        ]

    def _add_line(self, entry, item):
        from ..serializers import JournalLineCreateSerializer

        data = {'entry': entry.pk, **self._line_data(item)}
        serializer = JournalLineCreateSerializer(
            data=data, context={'request': self.request, 'revision': True})
        if not serializer.is_valid():
            raise ValidationError(f"New line: {self._first_error(serializer.errors)}")
        line = serializer.save()
        return {'line': line.line_no, 'added': True,
                'debit': str(line.debit), 'credit': str(line.credit)}

    # ── approvals ─────────────────────────────────────────────────────────────
    def _settle_approvals(self, entry, reason):
        """Restart the round when someone already approved; record the revision either way."""
        current = _current_approvals(entry)
        note = f"Revised by {self._actor_name()}: {reason}"

        if not someone_approved(entry):
            self._note_on_own_row(current, note)
            return False

        # Mark the round being replaced, so its history says why it ended.
        for row in current.filter(status='Pending'):
            row.comments = note
            row.save(update_fields=['comments'])
        restarted, message = ERPSignatoryApproval.reset_all_approvals(entry)
        if not restarted:
            raise ValidationError(message)
        model_name = capfirst(JournalEntry._meta.verbose_name)
        ERPSignatoryApproval.notify_current_layer(
            entry,
            f"Approval Required for {model_name}.",
            f"{model_name} {entry.doc_no} was revised and needs your approval again. {note}",
            model_name,
        )
        return True

    def _note_on_own_row(self, rows, note):
        """Keep the note in the pending row's action log, which approving later leaves intact."""
        employee_id = getattr(self.employee, 'employee_id', None)
        row = (rows.filter(status='Pending', role_approvers__employee_id=employee_id).first()
               if employee_id else None) or rows.filter(status='Pending').order_by('sequence').first()
        if row is None:
            return
        meta = dict(row.meta_data or {})
        meta[timezone.now().isoformat()] = {
            'employee_id': employee_id, 'employee_name': self._actor_name(),
            'layer_previous_status': row.status, 'layer_new_status': row.status,
            'layer_number': row.sequence, 'comment': note, 'revision': True,
        }
        row.meta_data = meta
        row.save(update_fields=['meta_data'])

    def _actor_name(self):
        if self.employee is not None:
            return self.employee.employee_full_name or self.employee.employee_id
        user = getattr(self.request, 'user', None)
        return getattr(user, 'username', '') or 'a superuser'

    @staticmethod
    def _first_error(errors):
        if isinstance(errors, dict):
            value = next(iter(errors.values()), 'Validation failed')
        else:
            value = errors
        if isinstance(value, (list, tuple)) and value:
            value = value[0]
        return str(value)
