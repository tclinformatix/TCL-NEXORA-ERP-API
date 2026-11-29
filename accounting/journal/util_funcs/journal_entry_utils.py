from system_manager.utils.metadata_builder import MetadataBuilder
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.db import transaction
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
        self.user_companies = self.user_access_service_utils.get_user_company()[1]

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    def utility_informations(self):
        """
        MetadataBuilder contract: ``?static=true`` -> statuses and ``companies``;
        ``?company_journals=true`` / ``?company_fiscal_period=true`` /
        ``?company_currency=true`` -> paged blocks; ``?accounting_condigurations=true``
        -> the company's chart type. All but ``static`` need a ``company_id`` the user may see.
        """
        from ..serializers import JournalSerializer
        builder = MetadataBuilder(self.request)
        if builder.wants('static'):
            all_statuses = [label for _, label in JournalEntry.STATUS]
            builder.add_value('journal_entry_statuses', ['All', *all_statuses])
            # The same list as {value, label} pairs. The list above is labels only, and the
            # filter happened to work because upper-casing a label lands on its value —
            # true for every status today and for none that contains a space. A multi-status
            # filter sends the values verbatim, so it needs them stated rather than inferred.
            builder.add_value('journal_entry_status_options',
                              [{'value': value, 'label': label} for value, label in JournalEntry.STATUS])
            builder.add_serializer('companies', self.user_companies, CompanyModelSnapshotSerializer)
        wanted = [k for k in ('company_journals', 'company_fiscal_period', 'company_currency',
                              'accounting_condigurations') if builder.wants(k)]
        if not wanted:
            return builder.build()
        builder.require_company()
        company = self._requested_company()
        if builder.wants('company_journals'):
            # The serializer reads each journal's company and default currency.
            builder.add_page('company_journals',
                             Journal.objects.filter(company=company)
                             .select_related('company', 'default_currency').order_by('name', '-created_at'),
                             lambda objs: JournalSerializer(objs, many=True).data, ['code', 'name'])
        if builder.wants('company_fiscal_period'):
            builder.add_page('company_fiscal_period',
                             FiscalYear.objects.filter(company=company).prefetch_related('fiscal_periods')
                             .order_by('-start_date'),
                             lambda years: [
                                 {f'{year.start_date} - {year.end_date}':
                                  FiscalPeriodSerializer(year.fiscal_periods.all(), many=True).data}
                                 for year in years])
        if builder.wants('company_currency'):
            builder.add_page('company_currency', Currency.objects.filter(company=company).order_by('code'),
                             lambda objs: CurrencyListSerializer(objs, many=True).data, ['code', 'name'])
        if builder.wants('accounting_condigurations'):
            builder.add_value('accounting_condigurations', {
                'coa_type': self.get_accounting_configuration_information(),
                'entity_types': [label for _, label in CompanyAccountingConfig.COA_ENTITY_TYPE_CHOICES],
            })
        return builder.build()

    def _requested_company(self):
        """
        The company named by the ``company_id`` query param, checked against the
        user's companies; None when the param is absent.

        Each utility read below used to repeat this check and a company lookup.
        It is resolved once per instance, from the permission-checked company list.
        """
        company_uuid = self.request.query_params.get('company_id')
        if not company_uuid:
            return None
        if getattr(self, '_requested_company_cache', None) is None:
            user_allowed_companies = self.user_access_service_utils.get_user_company()[1]
            SystemManager._check_user_company_permission(user_allowed_companies,company_uuid)
            company = next(
                (allowed for allowed in user_allowed_companies if str(allowed.id) == str(company_uuid)),
                None,
            )
            if company is None:
                try:
                    company = CompanyModelSnapShot.objects.get(id=company_uuid)
                except CompanyModelSnapShot.DoesNotExist:
                    logger.error(f"Error getting company with this uuid: {company_uuid}",exc_info=True)
                    raise
            self._requested_company_cache = company
        return self._requested_company_cache

    def get_accounting_configuration_information(self):
        """Returns the journals based on a company"""
        company = self._requested_company()
        if company is not None:
            try:
                configuration = CompanyAccountingConfig.objects.get(company=company)
            except CompanyAccountingConfig.DoesNotExist:
                raise
            return configuration.get_coa_type_display()
        return {}

    def get_journal(self):
        """Returns the journals based on a company"""
        from ..serializers import JournalSerializer
        company = self._requested_company()
        if company is not None:
            # The serializer reads each journal's company and default currency.
            journal = (Journal.objects.filter(company=company)
                       .select_related('company', 'default_currency')
                       .order_by('name','-created_at'))
            return JournalSerializer(journal,many=True).data
        return {}

    def _get_company(self):
        company = self.user_access_service_utils.get_user_company()[0]
        if not company:
            raise ValidationError("User company not found.")
        return company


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
    
    
    def get_queryset(self):
        return (JournalEntry.objects
                .select_related('company', 'journal', 'period', 'currency')
                .prefetch_related('lines', 'lines__account'))
        
    def get_next_doc_no_for_journal(self, journal: Journal, tx_date=None) -> tuple[str, int]:
        """
        Preview the next number without drawing it, in the month of the voucher date
        ``tx_date`` (today when omitted) — the same bucket JournalSequence.next_doc_no uses.
        """
        period_key = JournalSequence.period_key(tx_date or None)

        user_company = self.user_access_service_utils.get_user_company()[0]
        if not user_company:
            raise ValidationError("User company not found.")

        if journal.company.id != getattr(user_company, "id", None):
            raise ValidationError("voucher does not belong to the current user's company.")

        prefix = journal.sequence_prefix
        seq = JournalSequence.objects.filter(journal=journal).first()
        if seq and (seq.reset not in ('MONTH', 'YEAR') or seq.last_reset_year == period_key):
            current_no = seq.current_no
        else:
            current_no = 0
        next_no = max(current_no, JournalSequence.max_issued_number(journal, period_key)) + 1

        while JournalEntry.objects.filter(
            company=journal.company, doc_no=f"{prefix}-{period_key:04d}-{next_no:04d}"
        ).exists():
            next_no += 1
        return f"{prefix}-{period_key:04d}-{next_no:04d}", next_no
    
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
    
    #: What `ordering` may ask for on the voucher list. A whitelist rather than a pass-through
    #: to `order_by`, because that would let a caller sort on a related field and turn the
    #: list into an unbounded join.
    ORDERINGS = {
        'newest': ('-created_at', '-date', '-doc_no'),
        'oldest': ('created_at', 'date', 'doc_no'),
        'posting_date': ('-date', '-created_at', '-doc_no'),
        'doc_no': ('-doc_no', '-created_at'),
    }
    DEFAULT_ORDERING = 'newest'

    def _resolve_ordering(self):
        requested = str(self.request.query_params.get('ordering') or '').strip().lower()
        return self.ORDERINGS.get(requested, self.ORDERINGS[self.DEFAULT_ORDERING])

    def voucher_workflow_role(self, company_id):
        """
        What this user may do to a voucher in this company.

        There is no separate "post" permission — `voucher-management.submit` covers raising a
        voucher, and a voucher reaches POSTED when the last signatory approves it. So the
        posting power is not a permission at all: it is *being a signatory on the voucher
        chain*, which is what this reads.

        Read-only against the signatory layer — nothing here changes an engine, a layer or an
        approval.
        """
        from system_manager.signatory_layer.models import (
            ERPSignatoryApproval, ERPSignatoryEngine, ERPSignatoryLayer,
        )

        SystemManager._check_user_company_permission(self.user_companies, company_id)

        employee_id = getattr(getattr(self.request, 'user', None), 'employee_id', None)
        content_type = SystemManager._get_content_type('JournalEntry')

        engine = ERPSignatoryEngine.objects.filter(
            company__id=company_id, task_content_type=content_type,
        ).first()

        can_post = False
        if employee_id and engine:
            can_post = ERPSignatoryLayer.objects.filter(
                engine=engine, signatories__employee_id=employee_id,
            ).exists()
            if not can_post:
                # A layer this user was named on directly — line manager, department head,
                # project signatory — never appears among the engine's own layers, so the
                # engine alone would say no. A pending approval addressed to them says
                # otherwise.
                #
                # Two steps rather than a subquery: `task_object_id` is a CharField holding
                # a stringified UUID, so comparing it against a queryset of real UUIDs is a
                # type mismatch waiting to behave differently on a different database. The
                # ids come back as strings and go into an `id__in` that Django coerces
                # properly, and the slice keeps a prolific approver's list bounded.
                pending_task_ids = list(
                    ERPSignatoryApproval.objects
                    .filter(
                        task_content_type=content_type,
                        role_approvers__employee_id=employee_id,
                        status='Pending',
                    )
                    .values_list('task_object_id', flat=True)[:500]
                )
                if pending_task_ids:
                    # Scoped to this company's vouchers, so approving somewhere else does
                    # not leak a posting role into here.
                    can_post = JournalEntry.objects.filter(
                        company__id=company_id, id__in=pending_task_ids,
                    ).exists()

        return {
            'can_post': can_post,
            'has_signatory_engine': engine is not None,
        }

    def get_journal_entries(self):
        from ..serializers import JournalEntryListSerializer

        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        
        SystemManager._check_user_company_permission(self.user_companies,company_id)
        # Newest first, by when the voucher was *created*. It used to sort by posting date
        # and then ascending doc_no, which put a voucher raised this morning underneath one
        # raised last week whenever the two shared a posting date — the opposite of what a
        # list you have just added something to should do. Posting date and doc_no stay on
        # as tie-breakers, and `ordering` reaches the old order for anyone who wants it.
        qs = (
            self.get_queryset()
            # The list serializer reads only line amounts; get_queryset's
            # lines__account prefetch loaded an Account row for every line on the page.
            .prefetch_related(None)
            .filter(company__id=company_id)
            .prefetch_related('lines')
            .order_by(*self._resolve_ordering())
        )

        # Optional Filters
        status_filter = self.request.query_params.get('status','All')
        journal_id = self.request.query_params.get('journal_id')
        date_start = self.request.query_params.get('start_date')
        date_end = self.request.query_params.get('end_date')
        search = self.request.query_params.get('search')
        system_generated = self.request.query_params.get('is_system_generated')

        # `status` takes one value or a comma-separated list, so the page can ask for
        # "everything I can act on" — a submitter's drafts, or a poster's submitted and
        # reversed — in one request instead of one per status. A single value behaves
        # exactly as it always did.
        statuses = [
            part.strip().upper()
            for part in str(status_filter or '').split(',')
            if part.strip()
        ]
        if statuses and 'ALL' not in statuses:
            qs = qs.filter(status__in=statuses)

        # Machine-raised or hand-keyed. A payroll or GRN voucher carries
        # `is_system_generated`; anything a person typed does not.
        if system_generated not in (None, '', 'all', 'All', 'ALL'):
            qs = qs.filter(
                is_system_generated=str(system_generated).lower() in ('1', 'true', 'yes',
                                                                     'system'),
            )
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
            journal_entry = SystemManager.validate_user_access(JournalEntry,pk,self.user_companies)
        except JournalEntry.DoesNotExist:
            raise
        return JournalEntrySerializer(journal_entry,context={'request':self.request}).data
    
    @transaction.atomic
    def create_draft_entry(self,header_payload:dict,user_data:dict,doc_no:str=None):
        """
        Expected payload:
        {
            "journal":"uuid",
            "narration":"Text",
            "date":"Date",
            "reference":"CharField",
            "external_id":"CharField"
        }
        The voucher number is committed here (inside this atomic block) so the DRAFT already
        carries a stable, unique doc_no; PostingEngine.post_entry later leaves it untouched.
        """
        from ..serializers import (JournalEntrySerializer,JournalEntryCreateSerializer)
        SystemManager._check_user_company_permission(self.user_companies,header_payload['company'])
        serializer = JournalEntryCreateSerializer(data=header_payload)
        serializer.is_valid(raise_exception=True)
        entry: JournalEntry = serializer.save(doc_no=doc_no)
        if not doc_no:
            entry.doc_no = JournalSequence.next_doc_no(entry.journal, entry.date)
            entry.save(update_fields=['doc_no'])
        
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
        from .system_voucher_workflow import is_locked_system_voucher
        # Prepare data for serializer - map payload keys
        SystemManager._check_user_company_permission(self.user_companies,journal_entry.company.id)
        if is_locked_system_voucher(journal_entry):
            locked = sorted(k for k in payload if k not in ('narration', 'reference'))
            if locked:
                return False, (
                    f"Voucher {journal_entry.doc_no} was raised by a {journal_entry.system_source} "
                    f"document; only its narration and reference can be edited here "
                    f"(not {', '.join(locked)})."
                ), None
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

        # The numbering bucket before the edit — voucher type and voucher-date month.
        numbering_bucket = (journal_entry.journal_id, JournalSequence.period_key(journal_entry.date))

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
        # A draft moved to another month (or voucher type) is renumbered there, so its number
        # keeps agreeing with its voucher date. The old number is not reused; the voucher
        # numbering audit shows it as a gap.
        if instance.doc_no and (
            instance.journal_id, JournalSequence.period_key(instance.date)
        ) != numbering_bucket:
            instance.doc_no = JournalSequence.next_doc_no(instance.journal, instance.date)
            instance.save(update_fields=['doc_no'])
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
            SystemManager._check_user_company_permission(self.user_companies,entry.company.id)
            previous_data=JournalEntrySerializer(entry,context={'request':self.request}).data
            # Only draft, submitted entries can be archived.
            if entry.status.lower() in ['draft','submitted','resubmitted']:
                from accounting.payroll_accounting.utils.posting_reversal_service import (
                    assert_accrual_reversible,
                )
                try:
                    assert_accrual_reversible(entry)
                except ValidationError as e:
                    return False, ' '.join(e.messages)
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
                return True, f"Voucher entry {entry.doc_no} was archived."
            else:
                return False,f"Voucher entry {entry.doc_no} with status {entry.get_status_display()} cannot be archived. Entries only with Draft, Submitted OR Resubmitted status can be Archived"
        except Exception:
            raise

    @transaction.atomic
    def reverse_journal_entry(self,entry:JournalEntry):
        try:
            from ..serializers import JournalEntrySerializer
            SystemManager._check_user_company_permission(self.user_companies,entry.company.id)
            if entry.status.lower() != 'posted':
                return False, f"Only posted voucher entries can be reversed"
            from accounting.payroll_accounting.utils.posting_reversal_service import (
                assert_accrual_reversible,
            )
            try:
                assert_accrual_reversible(entry)
            except ValidationError as e:
                return False, ' '.join(e.messages)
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
            return True, f"Voucher entry {entry.doc_no} was reversed."
        except Exception:
            raise

    def get_journal_entry_history(self,pk):
        try:
            journal_entry = SystemManager.validate_user_access(JournalEntry,pk,self.user_companies)
            history_queryset = CRUDLog.objects.for_object(journal_entry).order_by('-timestamp')

            if not history_queryset.exists():
                return{
                    "id":str(journal_entry.pk),
                    "company":journal_entry.company.company_name,
                    "journal":journal_entry.journal.name,
                    "doc_no":journal_entry.doc_no,
                    "total_changes":0,
                    "message":"No history available for this voucher entry",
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
                    entry["summary"] = "Voucher Entry created"
                elif log_entry.action == 'DELETE':
                    entry["summary"] = "Voucher Entry deleted"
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
                response_data["created_by_ip"] = creation_log.ip_address or "Unknown"
            
            # Add last modification info if available
            if last_modification:
                response_data["last_modified_at"] = localtime(last_modification.timestamp).isoformat()
                response_data["last_modified_by"] = last_modification.user_display_name
                response_data["last_modified_by_type"] = last_modification.get_user_type_display_verbose()
                response_data["last_modified_by_ip"] = last_modification.ip_address or "Unknown"
            
            logger.info(f"Retrieved {len(formatted_history)} history records for Voucher Entry for the voucher {journal_entry.journal.name}")
            
            return response_data
        
        except JournalEntry.DoesNotExist:
            logger.warning(f"Voucher Entry with ID {pk} does not exist.")
            raise ValidationError(f"Voucher Entry with ID {pk} does not exist.")
        except DatabaseError as e:
            logger.error(f"Database error fetching voucher entry history: {str(e)}", exc_info=True)
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching voucher entry history: {str(e)}", exc_info=True)
            raise
    
    def _prepare_export_data(self, journal_entry_pk):
        """Check access and build the report data that the PDF and Excel exports share."""
        journal_entry = SystemManager.validate_user_access(JournalEntry,journal_entry_pk,self.user_companies)
        self.request._request.GET = self.request._request.GET.copy()
        self.request._request.GET['company_reference_id'] = journal_entry.company.reference_id
        accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=journal_entry.company.id)
        return accounting_balance_utils._get_journal_entry_information(journal_entry)

    def export_journal_entry(self,journal_entry_pk):
        data = self._prepare_export_data(journal_entry_pk)
        report_generation = AccountingMovementJournalEntryReportUtils(request=self.request,inline_pdf=True)
        return report_generation._generate_pdf(data)

    def excel_export_journal_entry(self, journal_entry_pk):
        data = self._prepare_export_data(journal_entry_pk)
        report_generation = AccountingMovementJournalEntryReportUtils(request=self.request)
        return report_generation._generate_excel(data)
    
    
    @transaction.atomic
    def fetch_journal_lines(self,entry:JournalEntry):
        try:
            from ..serializers import JournalLineSerializer
            SystemManager._check_user_company_permission(self.user_companies,entry.company.id)
            get_all_lines_for_journal=JournalLine.objects.filter(
                entry=entry
            ).order_by('created_at').all()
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
        from .system_voucher_workflow import is_locked_system_voucher
        try:
            journal_entry = JournalEntry.objects.get(pk=entry)
            SystemManager._check_user_company_permission(self.user_companies,journal_entry.company.id)
            if is_locked_system_voucher(journal_entry):
                raise ValidationError(
                    f"Lines cannot be added to voucher {journal_entry.doc_no}: its amounts come from "
                    f"a {journal_entry.system_source} document and must match its stock movement."
                )
            payload={
                'entry':entry,
                'account':account_id,
                'cost_center':cost_center_id,
                'description':description,
                'subsidiary_entity':subsidiary_entity_id or None,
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
        from ..serializers import JournalLineUpdateSerializer
        from .system_voucher_workflow import is_locked_system_voucher
        SystemManager._check_user_company_permission(self.user_companies,journal_line.entry.company.id)
        # Drafts are edited freely and a voucher under review by its signatory (checked in the
        # serializer); a posted, reversed or archived voucher is a ledger record and never changes.
        if journal_line.entry.status in ('POSTED', 'REVERSED', 'ARCHIVED'):
            return False, (
                f"Line no {journal_line.line_no} cannot be edited: voucher "
                f"{journal_line.entry.doc_no} is {journal_line.entry.get_status_display()}. "
                "Reverse it and raise a new voucher instead."
            )
        if is_locked_system_voucher(journal_line.entry):
            # A verifier may correct where a line lands (account, cost center, description);
            # the amounts and sub-ledger tag must keep matching the source document.
            for field, current in (('debit', journal_line.debit), ('credit', journal_line.credit)):
                if field in payload and Decimal(str(payload[field] or 0)) != (current or Decimal('0')):
                    return False, (
                        f"Line no {journal_line.line_no}: the {field} of a "
                        f"{journal_line.entry.system_source} voucher comes from its source document "
                        f"and cannot be changed."
                    )
            if 'subsidiary_entity_id' in payload and \
                    str(payload['subsidiary_entity_id'] or '') != str(journal_line.subsidiary_entity_id or ''):
                return False, (
                    f"Line no {journal_line.line_no}: the sub-ledger tag of a "
                    f"{journal_line.entry.system_source} voucher cannot be changed."
                )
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
        if 'subsidiary_entity_id' in payload:
            serializer_data['subsidiary_entity'] = payload['subsidiary_entity_id'] or None

        if Decimal(str(payload.get('debit') or 0)) > Decimal('0.00') and Decimal(str(payload.get('credit') or 0)) > Decimal('0.00'):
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
        from .system_voucher_workflow import is_locked_system_voucher
        SystemManager._check_user_company_permission(self.user_companies,journal_line.entry.company.id)
        if is_locked_system_voucher(journal_line.entry):
            return False, (
                f"Line no {journal_line.line_no} cannot be deleted: the voucher was raised by a "
                f"{journal_line.entry.system_source} document and must match its stock movement."
            )
        if journal_line.entry.status != 'DRAFT':
            return False, (
                f"Line no {journal_line.line_no} cannot be deleted. "
                f"Voucher status is {journal_line.entry.get_status_display()}. "
                "Voucher lines can only be deleted in DRAFT status."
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
        
        # Close the gap the deleted line left.
        JournalLine.renumber(entry)
        
        return True, f"Voucher Line no {deleted_line_no} was deleted successfully." 
    
    @transaction.atomic
    def submit_journal(self,entry:JournalEntry):
        try:
            SystemManager._check_user_company_permission(self.user_companies,entry.company.id)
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
                return False,f"Cannot submit voucher entry - {entry.doc_no} as system can not create submission information."

            #request to signtories
            model = SystemManager._get_content_type("JournalEntry")
            signatory_engine = ERPSignatoryEngine.objects.filter(company=entry.company,task_content_type=model).first()
            if signatory_engine is None:
                transaction.set_rollback(True)
                return False, ("No voucher approval chain is configured for this company, so the voucher "
                               "cannot be submitted. Set up a Signatory Engine for Journal Entry first.")
            signatory_engine_pk = signatory_engine.pk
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
                operation="Voucher Entry Submission"
            )
            return True, "Voucher Entry submitted for approval."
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
            SystemManager._check_user_company_permission(self.user_companies,entry.company.id)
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
                    return False,f"Cannot resubmit voucher entry - {entry.doc_no} as system can not create resubmission information."

                reset, message = ERPSignatoryApproval.reset_all_approvals(entry)
                if not reset:
                    transaction.set_rollback(True)
                    return False, message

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
                return False,f"Cannot resubmit voucher entry - {entry.doc_no} as Debit and Credit amounts are not balanced."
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
    def cascade_linked_documents(journal_entry):
        """
        Carry a posting through to the documents that were waiting on it.

        A payroll voucher is raised together with its satellites — the ``BankTransaction``
        that moves the bank book, the ``Cheque`` someone can walk into a bank with — and all
        of them are created unposted, because the voucher itself rests at SUBMITTED until
        finance posts it. ``payment_mechanism.post_linked_documents`` exists to finish that
        job and has always been documented as being called from here.

        It never was. So posting a salary disbursement moved the GL and left its bank
        transactions SUBMITTED and ``Cheque.posted_at`` null: the ledger said the money had
        gone, the bank book and the cheque register said it had not, and nothing reconciled.
        This is that call.

        Best-effort by design. The voucher is POSTED by the time we get here and that is the
        part that has to be right; a bank-book write that fails must be logged and fixed, not
        allowed to unwind an approval a person just gave.
        """
        if not getattr(journal_entry, 'system_source', ''):
            # Only the payroll family raises satellites this way. Everything else either has
            # no linked instrument, or posts one on its own document's lifecycle.
            return None
        try:
            from accounting.payroll_accounting.utils.payment_mechanism import (
                post_linked_documents,
            )
            return post_linked_documents(journal_entry)
        except Exception:
            logger.exception(
                "Voucher %s was posted but its linked bank transactions/cheques could not "
                "be posted with it. They are still unposted and need attention.",
                getattr(journal_entry, 'doc_no', None) or journal_entry.pk,
            )
            return None

    @transaction.atomic
    def post_journal_entry(self, entry: JournalEntry):
        """
        Post a SUBMITTED voucher by hand, for a company with no signatory chain for vouchers.

        **Why this has to exist.** A payroll voucher is raised SUBMITTED and routed into the
        maker-checker queue by ``payroll_accounting.utils.voucher_approval``. Where a company
        has no ``ERPSignatoryEngine`` configured for journal entries, that routing correctly
        declines to invent one and the voucher rests at SUBMITTED for someone to post — but
        there was no "someone to post" anywhere in the UI. ``get_can_submit`` requires DRAFT,
        and the only route to POSTED was a signatory approving a chain that does not exist.
        The voucher was stranded, and with it the month's salary expense.

        **What it is not.** It is not a way round an approval chain. If any
        ``ERPSignatoryApproval`` row exists for this voucher then the chain is live and this
        refuses: the approvers decide, and posting past them would make the queue a
        formality. It serves only the case where there is nobody to ask.

        Returns ``(ok, message)``.
        """
        SystemManager._check_user_company_permission(self.user_companies, entry.company.id)

        if entry.status == 'POSTED':
            return False, f"Voucher {entry.doc_no} is already posted."
        if entry.status not in ('SUBMITTED', 'RESUBMITTED'):
            return False, (
                f"Voucher {entry.doc_no} is {entry.status}. Only a submitted voucher can be "
                "posted; a draft has to be submitted first."
            )

        content_type = ContentType.objects.get_for_model(entry)
        if ERPSignatoryApproval.objects.filter(
            task_content_type=content_type, task_object_id=str(entry.pk),
        ).exists():
            return False, (
                f"Voucher {entry.doc_no} is in the approval queue. It is posted by its "
                "signatories approving the final layer, not from here."
            )

        # Revalidate rather than trust the state it was left in: the period may have closed,
        # or a line may have changed, since it was submitted.
        self.posting_engine.post_entry(entry)

        JournalEntryUtils.post_approval_logic(entry.pk)

        self.audit_logger.log_action(
            request=self.request,
            action='UPDATE',
            instance=entry,
            operation='Voucher Entry Posted (no signatory chain configured)',
        )
        return True, f"Voucher {entry.doc_no} posted."

    @staticmethod
    @transaction.atomic
    def post_approval_logic(journal_entry_id):
        try:
            journal_entry = JournalEntry.objects.get(pk=journal_entry_id)
            journal_entry.status = 'POSTED'
            journal_entry.save()
            # A reversing entry that went through verification: only now is the original undone.
            if journal_entry.reversal_of_id:
                JournalEntry.objects.filter(pk=journal_entry.reversal_of_id, status='POSTED') \
                    .update(status='REVERSED')
            JournalEntryUtils.cascade_linked_documents(journal_entry)
            JournalEntryUtils._notify_posted(journal_entry)

        except ValidationError:
            raise
        except JournalEntry.DoesNotExist:
            raise
        except Exception:
            raise

    @staticmethod
    def _notify_posted(journal_entry):
        """Tell the submitter and signatories. Best effort: the voucher is already posted, and a
        notification problem must not roll back an approval (and the ledger) a person just gave."""
        journal_entry_id = journal_entry.pk
        try:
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

                try:
                    sent_notification = JournalEntryUtils.hrm_server.post(api_endpoint,payload)
                except Exception:
                    sent_notification = None
                if not sent_notification:
                    logger.warning(
                        "Voucher %s posted, but the approval notification to %s was not sent.",
                        journal_entry.doc_no, getattr(people, 'employee_id', None),
                    )
        except Exception:
            logger.warning("Voucher %s posted, but its approval notifications were not sent.",
                           journal_entry.doc_no, exc_info=True)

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
