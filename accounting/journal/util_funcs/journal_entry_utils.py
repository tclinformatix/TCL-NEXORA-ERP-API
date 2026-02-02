from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Sum,F
from django.db.models.functions import Coalesce
from decimal import Decimal
from dateutil import parser as dateparser
from audit.models import CRUDLog
from ...models import (
    JournalEntry, JournalLine, Journal, JournalSequence,FiscalYear,
    FiscalPeriod,JournalEntryDraftUpdateInfo,JournalEntrySubmittedBy,
    Currency
)
from snapshot.serializers import CompanyModelSnapshotSerializer
from accounting.serializers import (FiscalPeriodSerializer,CurrencyListSerializer)
from snapshot.models import (CompanyModelSnapShot,EmployeeModelSnapshot)
from ..serializers import *
from ...utility_funcs.utils import AccountingUtils
from audit.mixins import AuditLogMixin
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from system_manager.signatory_layer.models import (ERPSignatoryEngine,ERPSignatoryApproval)
from system_manager.utils import SystemManager
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from sync_consumer.utils import HRMServiceClient
from ..posting_engine import PostingEngine

import logging
logger = logging.getLogger(__name__)

NOTIFICATION_LINK_DICT = {}

class JournalEntryUtils:
    """Utils for Journal Entry operations"""

    hrm_server = HRMServiceClient()
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.accounting_utils = AccountingUtils(request)
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(self.request)
        self.posting_engine = PostingEngine()

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        informations = {}
        try:
            all_statuses = list(map(lambda x:x[1],JournalEntry.STATUS))
            all_company = CompanyModelSnapShot.objects.all()
            informations['journal_entry_statuses'] = all_statuses
            informations['companies'] = CompanyModelSnapshotSerializer(all_company,many=True).data
            informations['company_journals'] = self.get_journal()
            informations['company_fiscal_period'] = self.get_fiscal_year_and_periods()
            informations['company_currency'] = self.get_currency()

            return informations
        except Exception as e:
            logger.error(f"Error getting Utility Informations from JournalUtils: {str(e)}",exc_info=True)
            raise

    def get_journal(self):
        """Returns the journals based on a company"""
        from ..serializers import JournalSerializer
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            journal = Journal.objects.filter(company=company)
            return JournalSerializer(journal,many=True).data
        return {}
    
    def get_fiscal_year_and_periods(self):
        """Returns the fiscal years and periods based on a company"""
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            fiscal_yrs = FiscalYear.objects.filter(company=company)
            fiscal_years = [
                {
                    f'{yrs.start_date} - {yrs.end_date}': FiscalPeriodSerializer(FiscalPeriod.objects.filter(fiscal_year=yrs),many=True).data
                }
                for yrs in fiscal_yrs
            ]
            return fiscal_years
        return {}
    
    def get_currency(self):
        """Returns the current based on company"""
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            currency = Currency.objects.filter(company=company)
            return CurrencyListSerializer(currency,many=True).data
        return {}

    def _get_company(self):
        company = self.accounting_utils.get_user_company()[0]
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

        user_company = self.accounting_utils.get_user_company()[0]
        if not user_company:
            raise ValidationError("User company not found.")
        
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
                return True
            else:
                get_last_submission_info.submitted_at=timezone.now()
                get_last_submission_info.save()
                return True
        except Exception:
            raise
    
    def get_entries(self):
        from ..serializers import JournalEntrySerializer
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

        return JournalEntrySerializer(qs,many=True).data
    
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
        from ..serializers import (JournalEntrySerializer,JournalEntryCreateSerializer)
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
    def update_journal_entry(self, journal_entry: JournalEntry, payload: dict, partial: bool = False):
        """
        Update journal entry with validation.
        Entries are only updatable if status is DRAFT.
        Excludes company, coa_entity_*, status, doc_no, 
        external_id (immutable after creation).

        """
        from ..serializers import JournalEntryUpdateSerializer
        # Prepare data for serializer - map payload keys
        serializer_data = {}
        
        field_mapping = {
            'journal_id': 'journal',
            'period_id': 'period',
            'currency_id': 'currency',
            'date': 'date',
            'reference': 'reference',
            'narration': 'narration'
        }
        
        for payload_key, serializer_key in field_mapping.items():
            if payload_key in payload:
                serializer_data[serializer_key] = payload[payload_key]
        
        # Use serializer for validation and update
        serializer = JournalEntryUpdateSerializer(
            journal_entry,
            data=serializer_data,
            partial=partial,
            context={'request':self.request}
        )
        
        if not serializer.is_valid():
            # Return first error message
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error), None
        
        # Save the instance
        instance = serializer.save()
        # validation
        self.posting_engine.post_entry(instance)
        
        # Log audit action
        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=instance
        )
        
        # Return serialized data
        return_data = {
            'id': str(instance.id),
            'doc_no': instance.doc_no,
            'status': instance.status,
            'date': instance.date.isoformat() if instance.date else None,
            'reference': instance.reference,
            'narration': instance.narration
        }
        
        return True, f"Journal Entry {instance.doc_no or instance.id} was updated successfully.", return_data
    
    @transaction.atomic
    def archive_journal_entry(self,entry:JournalEntry):
        try:
            from ..serializers import JournalEntrySerializer
            previous_data=JournalEntrySerializer(entry).data
            # Only draft, submitted entries can be archived.
            if entry.status.lower() in ['draft','submitted','resubmitted']:
                entry.status='ARCHIVED'
                entry.save()
                changed_data=JournalEntrySerializer(entry).data
                changes=self.audit_logger._get_changes(new_data=changed_data,old_data=previous_data)
                self.audit_logger.log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=entry,
                    changes=changes
                )
                return True, f"Journal entry {entry.doc_no} was archived."
            else:
                return False,f"Journal entry {entry.doc_no} with status {entry.get_status_display()} can not be archived. Entries only with Draft, Submitted OR Resubmitted status can be Archived"
        except Exception:
            raise

    @transaction.atomic
    def reverse_journal_entry(self,entry:JournalEntry):
        try:
            from ..serializers import JournalEntrySerializer
            previous_data=JournalEntrySerializer(entry).data
            data = self.request.data
            reversal_date = data.get('reversal_date')
            reason = data.get('reason','')

            self.posting_engine.reverse_entry(entry,reversal_date,reason)
            changed_data=JournalEntrySerializer(entry).data
            changes=self.audit_logger._get_changes(new_data=changed_data,old_data=previous_data)
            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=entry,
                changes=changes
            )
            return True, f"Journal entry {entry.doc_no} was reversed."
        except Exception:
            raise

    def get_journal_entry_history(self,pk):
        try:
            journal_entry = JournalEntry.objects.select_related('company','journal','period','currency').get(pk=pk)
            
            history_queryset = CRUDLog.objects.for_object(journal_entry).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(journal_entry.pk),
                    "company":journal_entry.company.company_name,
                    "journal":journal_entry.journal.name,
                    "doc_no":journal_entry.doc_no,
                    "total_changes":0,
                    "message":"No history available for this journal entry",
                    "history":[]
                }
            
            # formatted history
            formatted_history=[]
            
            for log_entry in history_queryset:
                # format each history entry
                entry={
                    "id":str(log_entry.id),
                    "timestamp":log_entry.timestamp.isoformat(),
                    "action":log_entry.action,
                    "action_type":log_entry.get_action_display(),
                    "performed_by":log_entry.user_display_name,
                    "user_type": log_entry.get_user_type_display_verbose(),
                    "description": log_entry.operation or f"{log_entry.get_action_display()}",
                    "ip_address": log_entry.ip_address or "Unknown",
                }
                # Process changes if any
                changes_made=[]
                if log_entry.changes:
                    for field_name,change_data in log_entry.changes.items():
                        old_value=change_data.get('old','N/A')
                        new_value=change_data.get('new','N/A')
                        
                        # Create human-readable field display
                        change_item = {
                            "field": field_name,
                            "field_name": _format_field_name(field_name),
                            "old_value": str(old_value),
                            "new_value": str(new_value),
                            "display": _format_change_display(field_name, old_value, new_value)
                        }
                        changes_made.append(change_item)
                
                entry["changes_made"] = changes_made
                entry["changes_count"] = len(changes_made)
                
                # Create summary
                if log_entry.action == 'CREATE':
                    entry["summary"] = "Journal Entry created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Journal Entry deleted"
                elif log_entry.action == 'UPDATE':
                    if changes_made:
                        changed_fields = [c['field'] for c in changes_made]
                        if len(changed_fields) == 1:
                            entry["summary"] = f"Updated {changed_fields[0]}"
                        else:
                            entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                    else:
                        entry["summary"] = "Updated (no changes recorded)"
                else:
                    entry["summary"] = log_entry.get_action_display()
                
                formatted_history.append(entry)
            # Get creation and last modification info
            creation_log = history_queryset.filter(action='CREATE').first()
            last_modification = history_queryset.exclude(action='CREATE').first()
            
            # Build response
            response_data = {
                "journal_entry_id": str(journal_entry.pk),
                "company": journal_entry.company.company_name,
                "journal_name": journal_entry.journal.name,
                "doc_no": journal_entry.doc_no,
                "status": journal_entry.status,
                "total_changes": history_queryset.count(),
                "history": formatted_history
            }
            
            # Add creation info if available
            if creation_log:
                response_data["created_at"] = creation_log.timestamp.isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Journal Entry for the journal {journal_entry.journal.name}")
            
            return response_data
        
        except JournalEntry.DoesNotExist:
            logger.warning(f"Journal Entry with ID {pk} does not exist.")
            raise ValidationError(f"Journal Entry with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching journal entry history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching journal entry history: {str(e)}", exc_info=True)
            raise
    
    @transaction.atomic
    def fetch_journal_lines(self,entry:JournalEntry):
        try:
            from ..serializers import JournalLineSerializer
            get_all_lines_for_journal=JournalLine.objects.filter(
                entry=entry
            ).order_by('line_no').all()
            debit_total,credit_total = self.posting_engine._sum_sides(entry)
            if get_all_lines_for_journal:
                data=JournalLineSerializer(get_all_lines_for_journal,many=True).data
                return data,debit_total,credit_total
        except Exception:
            raise
    
    @transaction.atomic
    def add_lines_to_journal_entry(self,entry,account_id,cost_center_id,description,debit,credit,subsidiary_entity_id=None):
        from ..serializers import JournalLineCreateSerializer,JournalLineSerializer
        try:
            payload={
                'entry':entry,
                'account':account_id,
                'cost_center':cost_center_id,
                'description':description,
                'subsidiary_entity_id':subsidiary_entity_id,
                'debit':debit,
                'credit':credit
            }
            print(payload)
            serializer=JournalLineCreateSerializer(data=payload)
            serializer.is_valid(raise_exception=True)
            line:JournalLine=serializer.save()
            # Update the JournalEntryUpdateInfo
            user_data=self.user_handler.prepare_user_data(self.request.user)
            try:
                print(entry)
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
        from ..serializers import JournalLineUpdateSerializer
        # # Early return if journal is not in DRAFT status
        # if journal_line.entry.status != 'DRAFT':
        #     return False, (
        #         f"Line no {journal_line.line_no} cannot be edited. "
        #         f"Journal status is {journal_line.entry.get_status_display()}. "
        #         "Journal lines can only be edited in DRAFT status."
        #     )
        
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
            partial=True,  # Allow partial updates,
            context= {'request':self.request}
        )
        
        if not serializer.is_valid():
            # Return first error message
            errors = serializer.errors
            first_error = next(iter(errors.values()))[0] if errors else "Validation failed"
            return False, str(first_error)
        
        # Save the instance
        instance = serializer.save()
        # validation
        self.posting_engine.post_entry(instance.entry)
        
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
            content_type = ContentType.objects.get_for_model(entry)
            if ERPSignatoryApproval.objects.filter(task_content_type=content_type,task_object_id=entry.id).exists():
                return False, f"You cannot submit now. you have to Resubmit"
            if entry.status.lower() in ['submitted','resubmitted','posted','reversed','archived']:
                return False, f"Already {entry.status}"
            
            entry.status='SUBMITTED'
            entry.save()

            entry = self.posting_engine.post_entry(entry,create=True)
            user_data=self.user_handler.prepare_user_data(user=self.request.user)
            submitted_by=self._update_journal_submit_info(
                entry=entry,user_data=user_data
            )
            
            if not submitted_by:
                transaction.set_rollback(True)
                return False,f"Can not submit journal entry - {entry.doc_no} as system can not create submission information."

            #request to signtories
            model = SystemManager._get_content_type("JournalEntry")
            signatory_engine_pk = ERPSignatoryEngine.objects.get(company=entry.company,task_content_type=model).pk
            payload = {
                "signatory_engine_id":signatory_engine_pk,
                "task_object_id":entry.pk,
                "model_name":"JournalEntry"
            }
            self.erp_signatory_approval_utils.create_approvals_for_task(payload)

            self.audit_logger.log_action(
                request=self.request,
                action='UPDATE',
                instance=entry,
                operation="Journal Entry Submission"
            )
            return True, "Journal Entry submitted for approval."
        except ERPSignatoryEngine.DoesNotExist:
            raise
        except Exception:
            raise

    def can_resubmit_journal(self,entry:JournalEntry):
        try:
            if entry.status.lower() in ['submitted','resubmitted','posted','reversed','archived']: # not in draft status
                return False, "Not in Draft Status"
            elif entry.can_resubmit:
                return True, "Can Resubmit" 
            else:
                return False,"Cannot Resubmit"
        except ContentType.DoesNotExist:
            return False, "Content Type not found for this entry"

    @transaction.atomic
    def resubmit_journal(self,entry:JournalEntry):
        try:
            content_type = ContentType.objects.get_for_model(entry)
            can_resubmit,message = self.can_resubmit_journal(entry)
            if not can_resubmit:
                return can_resubmit,message
            
            entry.status='RESUBMITTED'
            entry.can_resubmit = False
            entry.save()

            # First criteria of resubmitting a journal is to check if the debit-credit==0
            if(self.posting_engine.post_entry(entry)):
                user_data=self.user_handler.prepare_user_data(user=self.request.user)
                submitted_by=self._update_journal_submit_info(
                    entry=entry,user_data=user_data
                )
                if not submitted_by:
                    # Rollback
                    transaction.set_rollback(True)
                    return False,f"Can not resubmit journal entry - {entry.doc_no} as system can not create resubmission information."

                content_type = ContentType.objects.get_for_model(entry)
                model_name = capfirst(content_type.model_class()._meta.verbose_name)
                title = f"Approval Required for {model_name}."
                description = f"{model_name} requires approval."
                link = NOTIFICATION_LINK_DICT
                ERPSignatoryApproval.notify_current_layer(entry,title,description,link)
                
                self.audit_logger.log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=entry,
                    operation="Journal Entry Resubmitted"
                )
                return True, "Journal Entry Resubmitted for approval."
            else:
                return False,f"Cannot resubmit journal entry - {entry.doc_no} as Debit and Credit amounts are not balanced."
        except ERPSignatoryEngine.DoesNotExist:
            raise
        except Exception:
            raise
    
    def get_journal_lines_history(self,pk):
        try:
            journal_entry = JournalEntry.objects.get(pk=pk)
            response_data_list = []
            journal_entry_lines = JournalLine.objects.select_related('entry','account','cost_center').filter(entry=journal_entry)
            
            for jr_entr_line in journal_entry_lines:
                
                history_queryset = CRUDLog.objects.for_object(jr_entr_line).order_by('-timestamp')

                if not history_queryset.exists():
                    return{
                        "id":str(journal_entry.pk),
                        "company":journal_entry.company.company_name,
                        "journal":journal_entry.journal.name,
                        "doc_no":journal_entry.doc_no,
                        "total_changes":0,
                        "message":"No journal entry lines history available for this journal entry",
                        "history":[]
                    }
                
                # formatted history
                formatted_history=[]
                
                for log_entry in history_queryset:
                    # format each history entry
                    entry={
                        "id":str(log_entry.id),
                        "timestamp":log_entry.timestamp.isoformat(),
                        "action":log_entry.action,
                        "action_type":log_entry.get_action_display(),
                        "performed_by":log_entry.user_display_name,
                        "user_type": log_entry.get_user_type_display_verbose(),
                        "description": log_entry.operation or f"{log_entry.get_action_display()}",
                        "ip_address": log_entry.ip_address or "Unknown",
                    }
                    # Process changes if any
                    changes_made=[]
                    if log_entry.changes:
                        for field_name,change_data in log_entry.changes.items():
                            old_value=change_data.get('old','N/A')
                            new_value=change_data.get('new','N/A')
                            
                            # Create human-readable field display
                            change_item = {
                                "field": field_name,
                                "field_name": _format_field_name(field_name),
                                "old_value": str(old_value),
                                "new_value": str(new_value),
                                "display": _format_change_display(field_name, old_value, new_value)
                            }
                            changes_made.append(change_item)
                    
                    entry["changes_made"] = changes_made
                    entry["changes_count"] = len(changes_made)
                    
                    # Create summary
                    if log_entry.action == 'CREATE':
                        entry["summary"] = "Journal Entry Lines created"
                    elif log_entry.action == 'DELETE':
                        entry["summary"] = "Journal Entry Lines deleted"
                    elif log_entry.action == 'UPDATE':
                        if changes_made:
                            changed_fields = [c['field'] for c in changes_made]
                            if len(changed_fields) == 1:
                                entry["summary"] = f"Updated {changed_fields[0]}"
                            else:
                                entry["summary"] = f"Updated {len(changed_fields)} fields: {', '.join(changed_fields)}"
                        else:
                            entry["summary"] = "Updated (no changes recorded)"
                    else:
                        entry["summary"] = log_entry.get_action_display()
                    
                    formatted_history.append(entry)
                # Get creation and last modification info
                creation_log = history_queryset.filter(action='CREATE').first()
                last_modification = history_queryset.exclude(action='CREATE').first()
                
                # Build response
                response_data = {
                    "journal_entry_id": str(journal_entry.pk),
                    "company": journal_entry.company.company_name,
                    "journal_name": journal_entry.journal.name,
                    "doc_no": journal_entry.doc_no,
                    "status": journal_entry.status,
                    "total_changes": history_queryset.count(),
                    "history": formatted_history
                }
                
                # Add creation info if available
                if creation_log:
                    response_data["created_at"] = creation_log.timestamp.isoformat()
                    response_data["created_by"] = creation_log.user_display_name
                    response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
                
                # Add last modification info if available
                if last_modification:
                    response_data["last_modified_at"] = last_modification.timestamp.isoformat()
                    response_data["last_modified_by"] = last_modification.user_display_name
                    response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                
                logger.info(f"Retrieved {len(formatted_history)} history records for Journal Entry Lines for the Journal Entry {journal_entry.doc_no}")
                
                response_data_list.append(response_data)
            
            return response_data_list
        
        except JournalEntry.DoesNotExist:
            logger.warning(f"Journal Entry with ID {pk} does not exist.")
            raise ValidationError(f"Journal Entry with ID {pk} does not exist.")
        except JournalLine.DoesNotExist:
            logger.warning(f"Journal Line does not exist.")
            raise ValidationError(f"Journal Line with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching journal entry history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching journal entry history: {str(e)}", exc_info=True)
            raise

    @staticmethod
    def get_status_of_journal_entry(journal_entry_id):
        try:
            journal_entry = JournalEntry.objects.get(pk=journal_entry_id)
            return journal_entry.status
        except ValidationError:
            raise
        except JournalEntry.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    @transaction.atomic
    def post_approval_logic(journal_entry_id):
        try:
            journal_entry = JournalEntry.objects.get(pk=journal_entry_id)
            journal_entry.status = 'POSTED'
            journal_entry.save()
            #notify submited by person.
            submitted_by = JournalEntrySubmittedBy.objects.get(journal_entry=journal_entry)
            employee_id = submitted_by.submitted_by_user_id
            people = EmployeeModelSnapshot.objects.get(employee_id=employee_id)

            content_type = ContentType.objects.get_for_model(journal_entry)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approvals Approved for {model_name}."
            description = f"{model_name} has been Approved."
            link = NOTIFICATION_LINK_DICT
            api_endpoint = 'sync_provider/send-notification/'
            payload = {
                'employee_id':people.employee_id,
                'company_id':people.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            sent_notification = JournalEntryUtils.hrm_server.post(api_endpoint,payload)
            if not sent_notification:
                raise ValidationError("Notification not sent")

        except ValidationError:
            raise
        except JournalEntry.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    @transaction.atomic
    def post_rejection_logic(journal_entry_id):
        try:
            journal_entry = JournalEntry.objects.get(pk=journal_entry_id)
            journal_entry.status = 'DRAFT'
            journal_entry.can_resubmit = True
            journal_entry.save()
            content_type = ContentType.objects.get_for_model(journal_entry)
            journal_entry_signatories = ERPSignatoryApproval.objects.filter(task_content_type=content_type,task_object_id=journal_entry_id).order_by('sequence')
            for signatory_approval in journal_entry_signatories:
                signatory_approval.status = 'Pending'
                signatory_approval.action_at = None
                signatory_approval.action_by = None
                signatory_approval.comments = ''
                signatory_approval.save()

            #notify submited by person.
            submitted_by = JournalEntrySubmittedBy.objects.get(journal_entry=journal_entry)
            employee_id = submitted_by.submitted_by_user_id
            people = EmployeeModelSnapshot.objects.get(employee_id=employee_id)

            content_type = ContentType.objects.get_for_model(journal_entry)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approvals Rejected for {model_name}."
            description = f"{model_name} has been Rejected and reverted back to Draft status."
            link = NOTIFICATION_LINK_DICT
            api_endpoint = 'sync_provider/send-notification/'
            payload = {
                'employee_id':people.employee_id,
                'company_id':people.company_reference_id,
                'link':link,
                'title':title,
                'description':description
            }
            sent_notification = JournalEntryUtils.hrm_server.post(api_endpoint,payload)
            if not sent_notification:
                raise ValidationError("Notification not sent")

        except ValidationError:
            raise
        except JournalEntry.DoesNotExist:
            raise
        except Exception:
            raise