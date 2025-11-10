from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum,F
from django.db.models.functions import Coalesce
from decimal import Decimal
from dateutil import parser as dateparser

from ...models import (
    JournalEntry, JournalLine, Journal, JournalSequence,
    FiscalPeriod, Currency, Account,JournalEntryDraftUpdateInfo,JournalEntrySubmittedBy
)
from ..serializers import *

from ...utility_funcs.utils import AccountingUtils
from ...models import CompanyAccountingConfig
from audit.mixins import AuditLogMixin
from snapshot.models import CompanyModelSnapShot

import logging
logger = logging.getLogger(__name__)

class JournalEntryUtils:
    """Utils for Journal Entry operations"""

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)

    def _get_company(self):
        company = self.accounting_utils.get_user_company()
        if not company:
            raise ValidationError("User company not found.")
        return company

    def _get_year_from_payload_date(self, date_value):
        if hasattr(date_value, "year"):
            return date_value.year
        try:
            return dateparser.parse(str(date_value), fuzzy=True).year
        except Exception:
            raise ValidationError(f"Invalid date: {date_value}")

    def _find_period_for_date(self, company, on_date, require_open=True):
        qs = FiscalPeriod.objects.filter(
            fiscal_year__company=company,
            fiscal_year__start_date__lte=on_date,
            fiscal_year__end_date__gte=on_date,
            start_date__lte=on_date,
            end_date__gte=on_date,
        )
        if require_open:
            qs = qs.filter(status='OPEN')
        period = qs.first()
        if not period:
            raise ValidationError(f"No fiscal period found for {on_date}.")
        return period

    def _sum_entry(self, entry: JournalEntry):
        agg = entry.lines.aggregate(
            d=Coalesce(Sum('debit'), Decimal('0')),
            c=Coalesce(Sum('credit'), Decimal('0')),
        )
        return agg['d'], agg['c']

    def _ensure_draft(self, entry: JournalEntry):
        if entry.status != 'DRAFT':
            raise ValidationError("Only DRAFT entries can be modified.")

    def _apply_submitted_by(self, payload: dict):
        u = self.user_handler.prepare_user_data(user=self.request.user)
        # Expecting: user_type, content_type, user_id, display_name
        payload.update({
            'submitted_by_user_type': u.get('user_type'),
            'submitted_by_user_content_type': u.get('user_content_type'),
            'submitted_by_user_id': u.get('user_content_type'),
            'submitted_by_user_display_name': u.get('user_content_type'),
        })
        return payload

    def _apply_posted_by(self, entry: JournalEntry):
        u = self.user_handler.prepare_user_data(user=self.request.user)
        entry.posted_by_user_type = u.get('user_type')
        entry.posted_by_user_content_type = u.get('user_content_type')
        entry.posted_by_user_id = u.get('user_id')
        entry.posted_by_user_display_name = u.get('user_display_name')
    
    def _get_total_debit(self,entry:JournalEntry):
        try:
            agg=entry.lines.aggregate(d=Coalesce(Sum('debit'),Decimal('0')))
            return f"{agg['d']:.2f}"
        except Exception:
            raise
    
    def _get_total_credit(self,entry:JournalEntry):
        try:
            agg=entry.lines.aggregate(d=Coalesce(Sum('credit'),Decimal('0')))
            return f"{agg['d']:.2f}"
        except Exception:
            raise
    
    def _is_journal_balanced(self,entry:JournalEntry):
        
        total_debit=self._get_total_debit(entry=entry)
        total_credit=self._get_total_credit(entry=entry)
        if total_debit==total_credit:
            return True
        else:
            return False
                
    
    def get_queryset(self):
        return (JournalEntry.objects
                .select_related('company', 'journal', 'period', 'currency')
                .prefetch_related('lines', 'lines__account'))
        
    def get_next_doc_no_for_journal(self, journal: Journal, tx_year: int) -> str:
        """
        Returns the *suggested* next document number for the given journal & year
        WITHOUT mutating the JournalSequence.

        Logic:
          - If reset == YEAR and last_reset_year != tx_year => next_no = 1
          - Else => next_no = current_no + 1
          - Prefix = journal.sequence_prefix or derived from name
          - Format = "{prefix}-{tx_year}-{next_no:06d}"
        """
        # ---- sanity checks ----
        if not isinstance(tx_year, int) or tx_year < 1900 or tx_year > 9999:
            raise ValidationError("Invalid tx_year. Provide a 4-digit year (e.g., 2025).")

        user_company = self.accounting_utils.get_user_company()
        
        if journal.company.id != getattr(user_company, "id", None):
            raise ValidationError("Journal does not belong to the current user's company.")

        try:
            seq = JournalSequence.objects.select_related('journal').get(journal=journal)
        except JournalSequence.DoesNotExist:
            prefix = journal.sequence_prefix or self._derive_prefix(journal.name)
            logger.warning(
                "Sequence missing for journal %s (%s). Suggesting first number without persisting.",
                journal.id, journal.code or journal.name
            )
            doc_no=f"{prefix}-{tx_year}-000001"
            next_no=1
            return doc_no,next_no
        except Exception as e:
            logger.error("Unable to get next document no for Journal. %s", str(e), exc_info=True)
            raise

        if seq.reset == 'YEAR' and seq.last_reset_year != tx_year:
            next_no = 1
        else:
            next_no = (seq.current_no or 0) + 1

        prefix = journal.sequence_prefix or self._derive_prefix(journal.name)
        doc_no = f"{prefix}-{tx_year}-{next_no:06d}"
        return doc_no,next_no
    
    def _update_journal_update_info(self,entry:JournalEntry,user_data:dict):
        try:
            get_last_draft=JournalEntryDraftUpdateInfo.objects.filter(
                journal_entry=entry,
                drafted_by_user_type=user_data['user_type'],
                drafted_by_user_content_type=user_data['user_content_type'],
                drafted_by_user_id=user_data['user_id']
            ).first()
            if get_last_draft is None:
                new_update=JournalEntryDraftUpdateInfo.objects.create(
                    journal_entry=entry,
                    drafted_by_user_type=user_data['user_type'],
                    drafted_by_user_content_type=user_data['user_content_type'],
                    drafted_by_user_id=user_data['user_id'],
                    drafted_by_user_display_name=user_data['user_display_name']
                )
                new_update.save()
                return True
            else:
                get_last_draft.last_drafted_at=timezone.now()
                get_last_draft.save()
                return True
            
        except Exception as e:
            raise
    
    def _update_journal_submit_info(self,entry:JournalEntry,user_data:dict):
        try:
            get_last_submission_info=JournalEntrySubmittedBy.objects.filter(
                journal_entry=entry,
                submitted_by_user_type=user_data['user_type'],
                submitted_by_user_content_type=user_data['user_content_type'],
                submitted_by_user_id=user_data['user_id']
            ).first()
            if get_last_submission_info is None:
                new_submission=JournalEntrySubmittedBy.objects.create(
                    journal_entry=entry,
                    submitted_by_user_type=user_data['user_type'],
                    submitted_by_user_content_type=user_data['user_content_type'],
                    submitted_by_user_id=user_data['user_id'],
                    submitted_by_user_display_name=user_data['user_display_name']
                )
                new_submission.save()
            else:
                get_last_submission_info.submitted_at=timezone.now()
                get_last_submission_info.save()
                return True
        except Exception:
            raise
    
    def get_entries(self):
        company = self._get_company()
        qs = self.get_queryset().filter(company=company)

        # Optional Filters
        status_filter = self.request.query_params.get('status')
        journal_id = self.request.query_params.get('journal')
        date_on = self.request.query_params.get('date')

        if status_filter:
            qs = qs.filter(status=status_filter)
        if journal_id:
            qs = qs.filter(journal_id=journal_id)
        if date_on:
            try:
                d = dateparser.parse(str(date_on), fuzzy=True).date()
                qs = qs.filter(date=d)
            except Exception:
                raise ValidationError("Invalid 'date' filter value.")

        return JournalEntrySerializer(qs, many=True).data
    
    @transaction.atomic
    def create_draft_entry(self,header_payload:dict,doc_no:str,user_data:dict):
        """
        Expected payload:
        {
            "journal":"uuid",
            "narration":"Text",
            "date":"Date",
            "reference":"CharField",
            "external_id":"CharField"
        }
        """        
        # ---- create Journal Entry header ----
        serializer = JournalEntryCreateSerializer(data=header_payload)
        serializer.is_valid(raise_exception=True)
        entry: JournalEntry = serializer.save(doc_no=doc_no)
        
        # Create Information for JournalEntryDraftUpdateInfo
        self._update_journal_update_info(entry=entry,user_data=user_data)      
        
        # ---- optional lines ----
        # lines = data.get('lines') or []
        # if lines:
        #     self._replace_lines_core(entry, lines)
        
        # audit
        self.audit_logger.log_action(request=self.request, action='CREATE', instance=entry)
        
        return JournalEntrySerializer(entry).data
    
    @transaction.atomic
    def fetch_journal_lines(self,entry:JournalEntry):
        try:
            get_all_lines_for_journal=JournalLine.objects.filter(
                entry=entry
            ).order_by('line_no').all()
            if get_all_lines_for_journal:
                data=JournalLineSerializer(get_all_lines_for_journal,many=True).data
                return data
        except Exception:
            raise
    
    @transaction.atomic
    def add_lines_to_journal_entry(self,entry,account_id,cost_center_id,description,debit,credit):
        try:
            payload={
                'entry':entry,
                'account':account_id,
                'cost_center':cost_center_id,
                'description':description,
                'debit':debit,
                'credit':credit
            }
            serializer=JournalLineCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            line:JournalLine=serializer.save()
            
            # Update the JournalEntryUpdateInfo
            user_data=self.user_handler.prepare_user_data(self.request.user)
            try:
                self._update_journal_update_info(
                    entry=JournalEntry.objects.get(id=entry),
                    user_data=user_data
                )
            except JournalEntry.DoesNotExist:
                raise
            self.audit_logger.log_action(
                request=self.request,
                action='CREATE',instance=line
            )
            return JournalLineSerializer(line).data
        except ValidationError:
            raise
        except Exception:
            raise
    
    @transaction.atomic
    def update_journal_lines(self, journal_line: JournalLine, payload: dict):
        """
        Update journal line with validation.
        Lines are only updatable if Journal is in DRAFT status.
        """
        # Early return if journal is not in DRAFT status
        if journal_line.entry.status != 'DRAFT':
            return False, (
                f"Line no {journal_line.line_no} cannot be edited. "
                f"Journal status is {journal_line.entry.get_status_display()}. "
                "Journal lines can only be edited in DRAFT status."
            )
        
        # Prepare data for serializer - only include provided fields
        serializer_data = {}
        
        if 'account_id' in payload:
            serializer_data['account'] = payload['account_id']
        if 'cost_center_id' in payload:
            serializer_data['cost_center'] = payload['cost_center_id']
        if 'description' in payload:
            serializer_data['description'] = payload['description']
        if 'debit' in payload:
            serializer_data['debit'] = payload['debit']
        if 'credit' in payload:
            serializer_data['credit'] = payload['credit']
        
        # Use serializer for validation and update
        serializer = JournalLineUpdateSerializer(
            journal_line,
            data=serializer_data,
            partial=True  # Allow partial updates
        )
        
        if not serializer.is_valid():
            # Return first error message
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error)
        
        # Save the instance
        instance = serializer.save()
        
        # Log audit action
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        return True, f"Journal Line no {journal_line.line_no} was updated successfully."
    
    @transaction.atomic
    def delete_journal_line(self, journal_line: JournalLine):
        """
        Delete a journal line and reorder remaining line numbers.
        Lines are only deletable if Journal is in DRAFT status.
        """
        # Early return if journal is not in DRAFT status
        if journal_line.entry.status != 'DRAFT':
            return False, (
                f"Line no {journal_line.line_no} cannot be deleted. "
                f"Journal status is {journal_line.entry.get_status_display()}. "
                "Journal lines can only be deleted in DRAFT status."
            )
        
        entry = journal_line.entry
        deleted_line_no = journal_line.line_no
        
        # Delete the line
        journal_line.delete()
        
        # Log audit action
        self.audit_logger.log_action(
            request=self.request,
            action='DELETE',
            instance=journal_line
        )
        
        # Reorder remaining lines with line_no greater than deleted line
        # Decrement their line_no by 1
        JournalLine.objects.filter(
            entry=entry,
            line_no__gt=deleted_line_no
        ).update(line_no=F('line_no') - 1)
        
        return True, f"Journal Line no {deleted_line_no} was deleted successfully." 
    
    @transaction.atomic
    def submit_journal(self,entry:JournalEntry):
        try:
            # First criteria of submitting a journal is to check if the debit-credit==0
            if(self._is_journal_balanced(entry=entry)):
                user_data=self.user_handler.prepare_user_data(user=self.request.user)
                submitted_by=self._update_journal_submit_info(
                    entry=entry,user_data=user_data
                )
                if submitted_by==False:
                    # Rollback
                    transaction.set_rollback(True)
                    return False,f"Can not submit journal entry - {entry.doc_no} as system can not create submission information."
                self.audit_logger.log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=entry,
                    operation="Journal Entry Submission"
                )
                entry.status='SUBMITTED'
                entry.save()
                return True, f"Journal Entry - {entry.doc_no} was submitted successfully."
            else:
                return False,f"Can not submit journal entry - {entry.doc_no} as Debit and Credit amounts are not balanced."
        except Exception:
            raise 
    
    # @transaction.atomic
    # def update_entry(self, id=None):
    #     company = self._get_company()
    #     try:
    #         entry = self.get_queryset().get(id=id, company=company)
    #     except JournalEntry.DoesNotExist:
    #         raise ValidationError("Journal entry not found.")

    #     self._ensure_draft(entry)

    #     payload = self.request.data.copy()
    #     # Allowed header fields update
    #     updatable = {}
    #     if 'date' in payload and payload['date']:
    #         try:
    #             tx_date = dateparser.parse(str(payload['date']), fuzzy=True).date()
    #         except Exception:
    #             raise ValidationError("Invalid date format.")
    #         period = self._find_period_for_date(company, tx_date, require_open=True)
    #         updatable['date'] = tx_date
    #         updatable['period'] = str(period.id)

    #     if 'reference' in payload:
    #         updatable['reference'] = payload.get('reference')
    #     if 'narration' in payload:
    #         updatable['narration'] = payload.get('narration')
    #     if 'currency' in payload and payload['currency']:
    #         try:
    #             cur = Currency.objects.get(id=payload['currency'])
    #         except Currency.DoesNotExist:
    #             raise ValidationError("Invalid currency.")
    #         updatable['currency'] = str(cur.id)

    #     # COA context (must remain consistent with lines)
    #     for f in ('coa_entity_type', 'coa_entity_id', 'reference_id'):
    #         if f in payload:
    #             updatable[f] = payload.get(f) or ''

    #     old = JournalEntrySerializer(entry).data
    #     s = JournalEntrySerializer(entry, data=updatable, partial=True)
    #     s.is_valid(raise_exception=True)
    #     entry = s.save()

    #     changes = self.audit_logger._get_changes(old_data=old, new_data=JournalEntrySerializer(entry).data)
    #     self.audit_logger.log_action(request=self.request, action='UPDATE', instance=entry, changes=changes)

    #     return JournalEntrySerializer(entry).data

    # # ---------- lines ----------
    # @transaction.atomic
    # def replace_lines(self, entry_id):
    #     company = self._get_company()
    #     try:
    #         entry = self.get_queryset().get(id=entry_id, company=company)
    #     except JournalEntry.DoesNotExist:
    #         raise ValidationError("Journal entry not found.")
    #     self._ensure_draft(entry)

    #     lines = self.request.data.get('lines') or []
    #     return self._replace_lines_core(entry, lines)

    # def _replace_lines_core(self, entry: JournalEntry, lines_payload: list):
    #     # wipe existing
    #     entry.lines.all().delete()

    #     # create new lines
    #     created = []
    #     for ln in lines_payload:
    #         ln_payload = {
    #             'line_no': ln.get('line_no'),
    #             'account': ln.get('account'),
    #             'cost_center': ln.get('cost_center'),
    #             'description': ln.get('description'),
    #             'debit': ln.get('debit') or '0',
    #             'credit': ln.get('credit') or '0',
    #         }
    #         sl = JournalLineSerializer(data=ln_payload)
    #         sl.is_valid(raise_exception=True)
    #         line = sl.save(entry=entry)
    #         created.append(line.id)

    #     # validate totals
    #     d, c = self._sum_entry(entry)
    #     if d <= Decimal('0') and c <= Decimal('0'):
    #         raise ValidationError("Entry must have at least one non-zero amount.")
    #     if d != c:
    #         raise ValidationError(f"Entry must be balanced. Debit={d} Credit={c}")

    #     return JournalEntrySerializer(entry).data


    
        