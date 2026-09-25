from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from django.db.models import Sum
from django.db.models.functions import Coalesce
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType

from ..models import (JournalEntry,JournalLine,JournalSequence,FiscalPeriod,JournalEntryDraftUpdateInfo,
                      JournalEntrySubmittedBy)
from ..subsidiary_ledger_management.utils.sub_ledger_resolvers import ResolversAndValidators
from system_manager.signatory_layer.models import ERPSignatoryApproval

class PostingEngine:
    
    def __init__(self):
        self.subledger_resolver=ResolversAndValidators()

    def _sum_sides(self,entry:JournalEntry):
        totals = entry.lines.aggregate(
            debit=Coalesce(Sum('debit'),  Decimal('0')),
            credit=Coalesce(Sum('credit'), Decimal('0')),
        )
        return totals['debit'], totals['credit']
    
    def _validate_balanced(self,entry:JournalEntry):
        debit, credit = self._sum_sides(entry)
        if round(float(debit), 2) != round(float(credit), 2):
            raise ValidationError(f"Unbalanced entry: debit {debit} != credit {credit}")
    
    def _validate_coa_context(self,entry: JournalEntry):
        """Ensure lines' accounts match entry's COA context (Mother vs Entity)."""
        mother = entry.is_mother_coa()
        for ln in entry.lines.select_related('account'):
            acc = ln.account
            if mother:
                if acc.coa_entity_type or acc.coa_entity_id or acc.reference_id:
                    raise ValidationError("Mother-COA entry cannot use an entity COA account.")
            else:
                print(acc.coa_entity_type)
                print(entry.coa_entity_type)
                print(acc.coa_entity_id)
                print(entry.coa_entity_id)
                if (acc.coa_entity_type.lower() != entry.coa_entity_type.lower() or
                    acc.coa_entity_id != entry.coa_entity_id):
                    raise ValidationError("Entry COA context and Account COA context must match.")
    
    def _ensure_period_open(self,entry: JournalEntry):
        if getattr(entry.period, 'status', 'OPEN') != 'OPEN':
            raise ValidationError("Fiscal period is not OPEN.")
        
    def _ensure_create_validation(self,entry):
        if entry.status.lower() not in ['submitted']:
                raise ValidationError(f"Only Submitted entries can be posted.")
        if entry.lines.count() == 0:
            raise ValidationError("Error: Journal entry has no line items added")
    
    def post_entry(self,entry: JournalEntry,create=False,update=False,reversing=False):
        """
            Atomically validate and post a SUBMITTED entry:
            - period open
            - balanced
            - COA context consistent
            - assign doc_no from JournalSequence in the month of the entry's voucher date
        """
        if create:
            self._ensure_create_validation(entry)
        self._ensure_period_open(entry)
        self._validate_coa_context(entry)
        self._validate_balanced(entry)
        self.subledger_resolver.validate_journal_entry_subledger(entry)
        
        with transaction.atomic():
            # Issue a doc number ONLY when the entry doesn't already have one. Numbers are
            # committed at creation now (manual + system vouchers), so post_entry is idempotent:
            # it never overwrites an existing code and never draws (burns) a number it won't use.
            # This keeps draft->posted numbers stable and prevents sequence gaps from
            # submit/resubmit/reversing paths.
            if not entry.doc_no:
                entry.doc_no = JournalSequence.next_doc_no(entry.journal, entry.date)
            if reversing:
                entry.status = 'POSTED'
            entry.save()
            
            # entry.status = 'POSTED'
            # entry.posted_by_user_type = poster_user_type
            # entry.posted_by_user_content_type = ct
            # entry.posted_by_user_id = str(getattr(poster_user, 'pk', poster_user.id))
            # entry.posted_by_user_display_name = getattr(poster_user, 'get_full_name', lambda: str(poster_user))() or str(poster_user)
            # entry.save(update_fields=[
            #     'doc_no'
            #     #'status',
            #     # 'posted_by_user_type', 'posted_by_user_content_type', 'posted_by_user_id',
            #     # 'posted_by_user_display_name'
            # ])
        return entry
    
    def reverse_entry(self,original: JournalEntry, reversal_date, reason: str = None):
        """
        Full reversal:
        - create new entry with opposite lines
        - same journal, same COA context, same currency & period (period derived by date)
        - immediately POST it (with new doc_no)
        """
        if original.status != 'POSTED':
            raise ValidationError("Only POSTED entries can be reversed.")
        
        if not reversal_date:
            raise ValidationError("Reversal Date is Required")

        # derive open period by date (simplified)
        period = FiscalPeriod.objects.filter(
            fiscal_year__company=original.company, start_date__lte=reversal_date, end_date__gte=reversal_date, status='OPEN'
        ).first()
        if not period:
            raise ValidationError("No OPEN fiscal period found for the reversal date.")

        with transaction.atomic():
            rev = JournalEntry.objects.create(
                company=original.company,
                journal=original.journal,
                date=reversal_date,
                period=period,
                currency=original.currency,
                reference=f"Reversal of {original.doc_no}",
                doc_no=f"REV:{original.doc_no}",
                narration=reason or original.narration,
                status='DRAFT',
                reversal_of=original,
                coa_entity_type=original.coa_entity_type,
                coa_entity_id=original.coa_entity_id,
                reference_id=original.reference_id,
            )
            rev.refresh_from_db()

            # mirror lines (swap debit/credit), keep analysis tags. Subsidiary tags
            # (warehouse / supplier / etc.) are carried over so the reversal nets out in
            # the sub-ledger — without this the offsetting entry would be untagged and the
            # sub-ledger balance would never return to zero.
            new_lines = []
            for i, ln in enumerate(original.lines.all(), start=1):
                new_lines.append(JournalLine(
                    entry=rev, line_no=i, account=ln.account,
                    cost_center=ln.cost_center, description=f"Reversal: {ln.description or ''}",
                    debit=ln.credit, credit=ln.debit,
                    subsidiary_entity=ln.subsidiary_entity,
                    subsidiary_entity_type=ln.subsidiary_entity_type,
                    subsidiary_code=ln.subsidiary_code,
                    subsidiary_name=ln.subsidiary_name,
                ))
            JournalLine.objects.bulk_create(new_lines)

            # Copy created-by record
            original_draft = JournalEntryDraftUpdateInfo.objects.filter(journal_entry=original).first()
            if original_draft:
                JournalEntryDraftUpdateInfo.objects.create(
                    journal_entry=rev,
                    drafted_by_user_type=original_draft.drafted_by_user_type,
                    drafted_by_user_content_type=original_draft.drafted_by_user_content_type,
                    drafted_by_user_id=original_draft.drafted_by_user_id,
                    drafted_by_user_display_name=original_draft.drafted_by_user_display_name,
                )

            # Copy submitted-by record
            original_submit = JournalEntrySubmittedBy.objects.filter(
                journal_entry=original
            ).order_by('-submitted_at').first()
            if original_submit:
                JournalEntrySubmittedBy.objects.create(
                    journal_entry=rev,
                    submitted_by_user_type=original_submit.submitted_by_user_type,
                    submitted_by_user_content_type=original_submit.submitted_by_user_content_type,
                    submitted_by_user_id=original_submit.submitted_by_user_id,
                    submitted_by_user_display_name=original_submit.submitted_by_user_display_name,
                )

            # Copy approval records
            original_content_type = ContentType.objects.get_for_model(original)
            rev_content_type = ContentType.objects.get_for_model(rev)

            original_approvals = ERPSignatoryApproval.objects.filter(
                task_content_type=original_content_type,
                task_object_id=str(original.pk),
            ).order_by('sequence')

            for approval in original_approvals:
                new_approval = ERPSignatoryApproval.objects.create(
                    task_content_type=rev_content_type,
                    task_object_id=str(rev.pk),
                    layer=approval.layer,
                    role_type=approval.role_type,
                    sequence=approval.sequence,
                    approver_employee_id=approval.approver_employee_id,
                    approver_name=approval.approver_name,
                    approver_company=approval.approver_company,
                    approver_department=approval.approver_department,
                    approver_designation=approval.approver_designation,
                    status=approval.status,
                    comments=approval.comments,
                    action_by=approval.action_by,
                    action_by_employee_id=approval.action_by_employee_id,
                    action_by_name=approval.action_by_name,
                    action_by_department=approval.action_by_department,
                    action_by_designation=approval.action_by_designation,
                    action_at=approval.action_at,
                    meta_data=approval.meta_data.copy() if approval.meta_data else {},
                )
                new_approval.role_approvers.set(approval.role_approvers.all())

            # post the reversal
            self.post_entry(rev,reversing=True)

            # (policy) mark original as REVERSED
            original.status = 'REVERSED'
            original.save(update_fields=['status'])

        return rev
