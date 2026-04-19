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
from audit.mixins import AuditLogMixin
from audit.utils import _format_field_name,_format_change_display
from django.db import DatabaseError
from system_manager.signatory_layer.models import (ERPSignatoryEngine,ERPSignatoryApproval)
from system_manager.utils.system_manager_utils import SystemManager
from system_manager.signatory_layer.erp_signatory_approval.utils import ERPSignatoryApprovalUtils
from django.contrib.contenttypes.models import ContentType
from django.utils.text import capfirst
from sync_consumer.utils import HRMServiceClient
from ..posting_engine import PostingEngine
from django.utils.timezone import localtime, now
from system_manager.utils.pagination_utils import Pagination
from django.db.models import Q
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from ...accounting_movement.utils.account_balance_utils import AccountBalanceUtils
from ...reports.accounting_movement.utils.accounting_movement_report_journal_entry_utils import AccountingMovementJournalEntryReportUtils

import logging
logger = logging.getLogger(__name__)

NOTIFICATION_LINK_DICT = {
    'Voucher': 'accounting/voucher-details/{id}/'
}

class JournalEntryUtils:
    """Utils for Journal Entry operations"""

    hrm_server = HRMServiceClient()
    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()
        self.erp_signatory_approval_utils = ERPSignatoryApprovalUtils(request)
        self.posting_engine = PostingEngine()
        self.user_access_service_utils = UserAccessServiceUtils(request)

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    def utility_informations(self):
        """Helper functions to fetch utility informations"""
        informations = {}
        try:
            all_statuses = list(map(lambda x:x[1],JournalEntry.STATUS))
            all_statuses.insert(0,'All')
            all_company = self.user_access_service_utils.get_user_company()[1]
            informations['journal_entry_statuses'] = all_statuses
            informations['companies'] = CompanyModelSnapshotSerializer(all_company,many=True).data
            informations['company_journals'] = self.get_journal()
            informations['company_fiscal_period'] = self.get_fiscal_year_and_periods()
            informations['company_currency'] = self.get_currency()
            informations['accounting_condigurations'] = {
                'coa_type': self.get_accounting_configuration_information(),
                'entity_types':list(map(lambda x: x[1],CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES))
            }
            return informations
        except Exception as e:
            logger.error(f"Error getting Utility Informations from JournalUtils: {str(e)}",exc_info=True)
            raise

    def get_accounting_configuration_information(self):
        """Returns the journals based on a company"""
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            user_allowed_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_allowed_companies,company_uuid)
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            try:
                configuration = CompanyAccountingConfig.objects.get(company=company)
            except CompanyAccountingConfig.DoesNotExist:
                raise
            return configuration.get_coa_type_display()
        return {}

    def get_journal(self):
        """Returns the journals based on a company"""
        from ..serializers import JournalSerializer
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            user_allowed_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_allowed_companies,company_uuid)
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            journal = Journal.objects.filter(company=company).order_by('-created_at')
            return JournalSerializer(journal,many=True).data
        return {}
    
    def get_fiscal_year_and_periods(self):
        """Returns the fiscal years and periods based on a company"""
        company_uuid = self.request.query_params.get('company_id')
        if company_uuid:
            user_allowed_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_allowed_companies,company_uuid)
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
            user_allowed_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_allowed_companies,company_uuid)
            try:
                company = CompanyModelSnapShot.objects.get(id=company_uuid)
            except CompanyModelSnapShot.DoesNotExist:
                logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                raise
            currency = Currency.objects.filter(company=company)
            return CurrencyListSerializer(currency,many=True).data
        return {}

    def _get_company(self):
        company = self.user_access_service_utils.get_user_company()[0]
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
        # ---- sanity checks ----
        if not isinstance(tx_year, int) or tx_year < 1900 or tx_year > 9999:
            raise ValidationError("Invalid tx_year. Provide a 4-digit year (e.g., 2025).")

        user_company = self.user_access_service_utils.get_user_company()[0]
        if not user_company:
            raise ValidationError("User company not found.")

        if journal.company.id != getattr(user_company, "id", None):
            raise ValidationError("Journal does not belong to the current user's company.")

        # Use sequence_prefix if set, otherwise fall back to first word of journal name
        first_word_prefix = journal.name.split()[0].upper() if journal.name and journal.name.split() else "JRNL"
        prefix = journal.sequence_prefix or first_word_prefix

        try:
            seq = JournalSequence.objects.select_related('journal').get(journal=journal)
        except JournalSequence.DoesNotExist:
            logger.warning(
                "Sequence missing for journal %s (%s). Suggesting first number without persisting.",
                journal.id, journal.code or journal.name,
            )
            next_no = 1
        except Exception as e:
            logger.error("Unable to get next document no for Journal. %s", str(e), exc_info=True)
            raise
        else:
            if seq.reset == 'YEAR' and seq.last_reset_year != tx_year:
                next_no = 1
            else:
                next_no = (seq.current_no or 0) + 1

        while True:
            doc_no = f"{prefix}-{tx_year}-{next_no:06d}"
            if not JournalEntry.objects.filter(journal=journal, doc_no=doc_no).exists():
                break
            if first_word_prefix != prefix:
                prefix = first_word_prefix 
            else:
                next_no += 1               

        return doc_no, next_no
    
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
                get_last_draft.last_drafted_at=now()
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
                get_last_submission_info.submitted_at=now()
                get_last_submission_info.save()
                return True
        except Exception:
            raise
    
    def get_journal_entries(self):
        from ..serializers import JournalEntryListSerializer

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        user_companies=self.user_access_service_utils.get_user_company()[1]
        SystemManager._check_user_company_permission(user_companies,company_id)
        qs = self.get_queryset().filter(company__id=company_id).order_by('-created_at','-doc_no','-date')

        # Optional Filters
        status_filter = self.request.query_params.get('status','All')
        journal_id = self.request.query_params.get('journal_id')
        date_start = self.request.query_params.get('start_date')
        date_end = self.request.query_params.get('end_date')
        search = self.request.query_params.get('search')

        if status_filter.lower() != 'all':
            qs = qs.filter(status=status_filter)
        if journal_id:
            qs = qs.filter(journal_id=journal_id)
        if date_start:
            try:
                d = dateparser.parse(str(date_start), fuzzy=True).date()
                qs = qs.filter(date__gte=d)
            except Exception:
                raise ValidationError("Invalid 'date' filter value.")
        if date_end:
            try:
                d = dateparser.parse(str(date_end), fuzzy=True).date()
                qs = qs.filter(date__lte=d)
            except Exception:
                raise ValidationError("Invalid 'date' filter value.")
        if search:
            search = search.strip()
            qs = qs.filter(Q(doc_no__icontains = search)| Q(journal__name__icontains=search))

        paginator = Pagination()
        page = paginator.paginate_queryset(qs, self.request)
        serializer=JournalEntryListSerializer(page,many=True,context={'request':self.request})

        data = paginator.get_paginated_response(serializer.data)

        return data

    def get_journal_entry(self,pk):
        from ..serializers import JournalEntrySerializer
        try:
            user_companies=self.user_access_service_utils.get_user_company()[1]
            journal_entry = JournalEntry.objects.filter(company__in=user_companies,id=pk).first()
            if not journal_entry:
                raise ValidationError("You do not have access to view this.")
        except JournalEntry.DoesNotExist:
            raise
        return JournalEntrySerializer(journal_entry,context={'request':self.request}).data
    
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
        
        return JournalEntrySerializer(entry,context={'request':self.request}).data
    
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
            'narration': 'narration',
            'coa_entity_type': 'coa_entity_type',
            'coa_entity_id': 'coa_entity_id',
            'reference_id': 'reference_id'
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
            previous_data=JournalEntrySerializer(entry,context={'request':self.request}).data
            # Only draft, submitted entries can be archived.
            if entry.status.lower() in ['draft','submitted','resubmitted']:
                entry.status='ARCHIVED'
                entry.save()
                changed_data=JournalEntrySerializer(entry,context={'request':self.request}).data
                changes=self.audit_logger._get_changes(new_data=changed_data,old_data=previous_data)
                self.audit_logger.log_action(
                    request=self.request,
                    action='UPDATE',
                    instance=entry,
                    changes=changes
                )
                return True, f"Journal entry {entry.doc_no} was archived."
            else:
                return False,f"Journal entry {entry.doc_no} with status {entry.get_status_display()} cannot be archived. Entries only with Draft, Submitted OR Resubmitted status can be Archived"
        except Exception:
            raise

    @transaction.atomic
    def reverse_journal_entry(self,entry:JournalEntry):
        try:
            from ..serializers import JournalEntrySerializer
            if entry.status.lower() != 'posted':
                return False, f"Only posted journal entries can be reversed"
            previous_data=JournalEntrySerializer(entry,context={'request':self.request}).data
            data = self.request.data
            reversal_date = data.get('reversal_date')
            reason = data.get('reason','')

            self.posting_engine.reverse_entry(entry,reversal_date,reason)
            changed_data=JournalEntrySerializer(entry,context={'request':self.request}).data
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
                    "timestamp":localtime(log_entry.timestamp).isoformat(),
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
                response_data["created_at"] = localtime(creation_log.timestamp).isoformat()
                response_data["created_by"] = creation_log.user_display_name
                response_data["created_by_type"] = creation_log.get_user_type_display_verbose()
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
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
    
    def export_journal_entry(self,journal_entry_pk):
        try:
            
            journal_entry = JournalEntry.objects.select_related('company').get(pk=journal_entry_pk)
            self.request._request.GET = self.request._request.GET.copy()
            self.request._request.GET['company_reference_id'] = journal_entry.company.reference_id
            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=journal_entry.company.reference_id)
            journal_entry = accounting_balance_utils._get_journal_entry_information(journal_entry)
            report_generation = AccountingMovementJournalEntryReportUtils(request=self.request,inline_pdf=True)
            return report_generation._generate_pdf(journal_entry)

        except Exception:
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
            return {},Decimal('0.00'), Decimal('0.00')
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
        
        if Decimal(payload['debit']) > Decimal('0.00') and Decimal(payload['credit']) > Decimal('0.00'):
            raise ValidationError("Cannot entry both debit and credit balance")
        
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
        # self.posting_engine.post_entry(instance.entry)
        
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
                return False, f"Cannot Submit Journl Entry Now. Can be Resubmitted"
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
                return False,f"Cannot submit journal entry - {entry.doc_no} as system can not create submission information."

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
                    return False,f"Cannot resubmit journal entry - {entry.doc_no} as system can not create resubmission information."

                journal_entry_signatories = ERPSignatoryApproval.objects.filter(task_content_type=content_type,task_object_id=entry.id).order_by('sequence')
                for signatory_approval in journal_entry_signatories:
                    signatory_approval.status = 'Pending'
                    signatory_approval.action_at = None
                    signatory_approval.action_by = None
                    signatory_approval.comments = ''
                    signatory_approval.save()

                content_type = ContentType.objects.get_for_model(entry)
                model_name = capfirst(content_type.model_class()._meta.verbose_name)
                title = f"Approval Required for {model_name}."
                description = f"{model_name} requires approval."
                ERPSignatoryApproval.notify_current_layer(entry,title,description,model_name)
                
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
    def get_list_information_of_journal_entry(journal_entry_id):
        try:
            information = {}
            journal_entry = JournalEntry.objects.select_related('journal').get(pk=journal_entry_id)
            
            information['journal_doc_no'] = journal_entry.doc_no
            information['journal_type'] = journal_entry.journal.name
            information['date'] = journal_entry.date

            return information
        except ValidationError:
            raise
        except JournalEntry.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    def get_detail_information_of_journal_entry(request,journal_entry_id):
        try:
            from ..serializers import JournalEntryDetailSerializer
            journal_entry = JournalEntry.objects.select_related('journal').get(pk=journal_entry_id)
            return JournalEntryDetailSerializer(journal_entry,context={'request':request}).data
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
            # Nofity every one ( submitted by and all signatories )
            submitted_by = JournalEntrySubmittedBy.objects.filter(journal_entry=journal_entry).order_by('-pk').first()
            employee_id = submitted_by.submitted_by_user_id

            people_list = []
            people_list.append(EmployeeModelSnapshot.objects.get(employee_id=employee_id))

            all_approvers = ERPSignatoryApproval.objects.filter(task_object_id=journal_entry_id)
            for approver in all_approvers:
                people_list.append(approver.role_approvers.first())

            content_type = ContentType.objects.get_for_model(journal_entry)
            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approvals Approved for {model_name}."
            description = f"{model_name} has been Approved."
            path_template = NOTIFICATION_LINK_DICT.get(model_name)
            if not path_template:
                raise ValidationError("Notification link not created")

            api_endpoint = 'sync_provider/send-notification/'
            for people in people_list:
                format_data = {
                    "id": journal_entry_id
                }
                try:
                    link = path_template.format(**format_data)
                except KeyError as e:
                    raise ValidationError(f"Missing key in URL template: {e}")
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

            rejected_approval = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=journal_entry_id,
                status='Rejected'
            ).order_by('-sequence').first()

            people_list = []
            submitted_by = JournalEntrySubmittedBy.objects.filter(
                journal_entry=journal_entry
            ).order_by('-pk').first()

            if submitted_by:
                people_list.append(
                    EmployeeModelSnapshot.objects.get(employee_id=submitted_by.submitted_by_user_id)
                )

            if rejected_approval:
                relevant_approvals = ERPSignatoryApproval.objects.filter(
                    task_content_type=content_type,
                    task_object_id=journal_entry_id,
                    sequence__lte=rejected_approval.sequence
                )
                for approver in relevant_approvals:
                    role_approver = approver.role_approvers.first()
                    if role_approver:
                        people_list.append(role_approver)

            model_name = capfirst(content_type.model_class()._meta.verbose_name)
            title = f"Approvals Rejected for {model_name}."
            description = f"{model_name} has been Rejected and reverted back to Draft status."
            path_template = NOTIFICATION_LINK_DICT.get(model_name)
            if not path_template:
                raise ValidationError("Notification link not created")

            api_endpoint = 'sync_provider/send-notification/'
            for people in people_list:
                format_data = {
                    "id": journal_entry_id
                }
                try:
                    link = path_template.format(**format_data)
                except KeyError as e:
                    raise ValidationError(f"Missing key in URL template: {e}")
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