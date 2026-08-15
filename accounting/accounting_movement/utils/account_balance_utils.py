from decimal import Decimal
from datetime import date
from typing import Dict, Any, Set

from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce
from django.core.exceptions import ValidationError
from accounting.constants import BALANCE_STATUSES
from accounting.models import Account
from accounting.models import (JournalLine,JournalEntry, JournalEntryDraftUpdateInfo,
                               JournalEntrySubmittedBy)
from snapshot.models import CompanyModelSnapShot
from datetime import timedelta,datetime
from num2words import num2words
from urllib.parse import urlencode
from authentication.report_token_utils import create_report_token
import os


class AccountBalanceUtils:
    """
    Utils to calculate hierarchical account balances.
    
    Calculation Logic:
    - Opening Balance: Sum of (debit - credit) for balance-bearing entries before start_date
    - Period Debit: Sum of debits within date range for balance-bearing entries
    - Period Credit: Sum of credits within date range for balance-bearing entries
    - Closing Balance: Opening Balance + Total Debit - Total Credit

    Balance Aggregation:
    - Each account's balance includes transactions from itself AND all descendants
    - Balance-bearing entries are POSTED and REVERSED (accounting.constants.BALANCE_STATUSES).
      REVERSED is included so a reversal nets to zero: the mirror voucher is POSTED while the
      original is flipped to REVERSED, so counting POSTED alone would include the mirror,
      drop the original, and report a phantom balance of the reversed amount.

    Logic Flow for separate methods:
    -> Account Selected -> Will return Child Accounts and total balances (loops until an account has no children) for the date range
    -> Account Selected (no Children) -> Will return the journal lines of that account for the date range with journal entries
    -> Journal Entry Selected -> Wil return full journal lines of that journal entry
    """
    
    # Retained for any caller that still reads it; balance queries use BALANCE_STATUSES.
    POSTED_STATUS = 'POSTED'
    BALANCE_STATUSES = BALANCE_STATUSES

    @staticmethod
    def _parse_date(value):
        """
        Coerce a reporting date to a ``date``.

        Accepts either a ``date``/``datetime`` (e.g. the ``timezone.now().date()``
        default) or a 'YYYY-MM-DD' string (e.g. an ``end_date`` query param), so
        callers never have to guarantee the type up front. Returns ``None`` for
        empty/unparseable input.
        """
        if not value:
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        try:
            return datetime.strptime(str(value), "%Y-%m-%d").date()
        except ValueError:
            return None

    @classmethod
    def _to_display_date(cls, value):
        """Format a date-or-'YYYY-MM-DD'-string as 'DD/MM/YYYY' (blank if empty)."""
        parsed = cls._parse_date(value)
        return parsed.strftime("%d/%m/%Y") if parsed else ''

    def __init__(self, request,company_id, start_date: date = None, end_date: date = None,
                 coa_entity_type: str = '', coa_entity_id: str = '', 
                 reference_id: str = ''):
        """
        Initialize the service with query parameters.
        
        Args:
            company: CompanyModelSnapShot instance
            start_date: Start of the reporting period
            end_date: End of the reporting period
            coa_entity_type: COA entity type filter (empty for mother COA)
            coa_entity_id: COA entity ID filter (empty for mother COA)
            reference_id: Reference ID filter (empty for mother COA)
        """
        self.request = request
        self.company = CompanyModelSnapShot.objects.get(id=company_id)
        self.start_date = start_date
        self.end_date = end_date

        # Reporting-window validation (central chokepoint — movement, ledger,
        # journal-entry and export paths all construct this util).
        _start = self._parse_date(start_date)
        _end = self._parse_date(end_date)
        if _start and _end and _start > _end:
            raise ValidationError("'Date From' cannot be after 'Date To'.")

        self.coa_entity_type = coa_entity_type or ''
        self.coa_entity_id = coa_entity_id or ''
        self.reference_id = reference_id or ''
        
        # Caching for descendant IDs to avoid repeated queries
        self._descendant_cache: Dict[str, Set[int]] = {}
    
    def _get_base_account_queryset(self):
        """Get base queryset for accounts filtered by company and COA context."""

        return Account.objects.filter(
            company=self.company,
            coa_entity_type=self.coa_entity_type,
            coa_entity_id=self.coa_entity_id,
            reference_id=self.reference_id,
        ).order_by('code')
    
    def _get_all_descendant_ids(self, account) -> Set[int]:
        """
        Get all descendant account IDs for a given account (including itself).
        Uses caching to avoid repeated traversals.
        """
        cache_key = str(account.id)
        
        if cache_key in self._descendant_cache:
            return self._descendant_cache[cache_key]
        
        descendant_ids = {account.id}
        
        # Get immediate children
        children = self._get_base_account_queryset().filter(parent=account)
        
        for child in children:
            # Recursively get descendants of each child
            child_descendants = self._get_all_descendant_ids(child)
            descendant_ids.update(child_descendants)
        
        self._descendant_cache[cache_key] = descendant_ids
        # Return the set consistently (cache-hit returns the set too) so callers
        # get a stable type; `account_id__in` accepts any iterable.
        return descendant_ids
    
    def _get_posted_journal_line_querysets(self, account_ids: Set[int]):
        """
        Get base queryset for balance-bearing journal lines for given accounts.

        POSTED **and** REVERSED — see accounting.constants.BALANCE_STATUSES. A reversal
        posts a mirror as POSTED and flips the original to REVERSED, so both sides have to
        be summed for the pair to cancel out.
        """

        return JournalLine.objects.select_related('entry','subsidiary_entity').filter(
            entry__company=self.company,
            entry__status__in=self.BALANCE_STATUSES,
            account_id__in=account_ids,
        )
    
    def _calculate_opening_balance(self, account_ids: Set[int]) -> Decimal:
        """
        Calculate opening balance (sum of debit - credit) before start_date.
        """
        lines_qs = self._get_posted_journal_line_querysets(account_ids).filter(
            entry__date__lt=self.start_date
        )
        
        result = lines_qs.aggregate(
            total_debit=Coalesce(
                Sum('debit'), 
                Decimal('0.00'),
                output_field=DecimalField()
            ),
            total_credit=Coalesce(
                Sum('credit'), 
                Decimal('0.00'),
                output_field=DecimalField()
            ),
        )
        
        return (result['total_debit']) - (result['total_credit'])
    
    def _calculate_period_movements(self, account_ids: Set[int]) -> tuple:
        """
        Calculate total debit and credit within the date range.
        Returns (total_debit, total_credit)
        """
        lines_qs = self._get_posted_journal_line_querysets(account_ids).filter(
            entry__date__gte=self.start_date,
            entry__date__lte=self.end_date,
        )
        
        result = lines_qs.aggregate(
            total_debit=Coalesce(
                Sum('debit'), 
                Decimal('0.00'),
                output_field=DecimalField()
            ),
            total_credit=Coalesce(
                Sum('credit'), 
                Decimal('0.00'),
                output_field=DecimalField()
            ),
        )
        
        return (result['total_debit'],result['total_credit'])
    
    def _get_posted_journal_lines(self,account,opening_balance):
        """
        Returns the journal lines in details for an account
        """
        data = {}
        total = Decimal(opening_balance)
        journal_lines = self._get_posted_journal_line_querysets({account.id}).filter(
            entry__date__gte=self.start_date,
            entry__date__lte=self.end_date,
        ).order_by('entry__date')

        for i,line in enumerate(journal_lines):
            if line.debit > 0:
                total += line.debit
            else:
                total -= line.credit
            temp_dictionary = {
                'date':line.entry.date.strftime("%d %b %Y"),
                'journal_doc_no':line.entry.doc_no,
                'journal_pk':line.entry.pk,
                'journal_entry_link':self._build_export_link_for_journal_entry(line.entry.id),
                'narration':line.entry.narration,
                'debit_balance': line.debit,
                'credit_balance': line.credit,
                'balance':total
                }
            data[f"{i+1}"] = temp_dictionary
        return data
    
    def _get_account_balance_information(self, account=None) -> Dict[str, Any]:

        """
        Movement summary for a PARENT account.

        Returns the account's own consolidated balances (itself + every
        descendant) plus one row per IMMEDIATE child, each child consolidated
        over its own subtree. Deeper levels are fetched lazily when the caller
        drills into a child, so the first fetch never flattens the whole tree.
        """

        if account is None:
            account = self._get_base_account_queryset().first()

        # Consolidated balances for the selected account (itself + all descendants).
        subtree_ids = self._get_all_descendant_ids(account)
        opening_balance = self._calculate_opening_balance(subtree_ids)
        total_debit, total_credit = self._calculate_period_movements(subtree_ids)
        closing_balance = opening_balance + total_debit - total_credit

        # One row per immediate child only (lazy drill-down handles deeper levels).
        child_rows, child_totals = self._get_immediate_child_account_balances(account)
        immediate_child_account_balances = (child_rows, child_totals)
        return {
            'main_account_information':
                {
                    'title':'Accounting Movement Report',
                    'account_code': account.code if account else '',
                    'account_name': account.name if account else 'All Accounts',
                    'from': self._to_display_date(self.start_date),
                    'to': self._to_display_date(self.end_date),
                    'company_name': self.company.company_name
                },
            'main_account_balances_total':
                {
                    'normal_balance': account.normal_balance if account else 'All Accounts',
                    'opening_balance': opening_balance,
                    'total_debit': total_debit,
                    'total_credit': total_credit,
                    'closing_balance': closing_balance,
                },
            'child_account_informations': immediate_child_account_balances[0],
            'total_balances': immediate_child_account_balances[1]
            
        }
    
    def _get_account_journal_lines(self,account:Account):
        """
        This method is used when an account has no children
        """

        account_opening_balance = self._calculate_opening_balance({account.id})

        journal_lines = self._get_posted_journal_lines(account,account_opening_balance)
        total_debit, total_credit = self._calculate_period_movements({account.pk})
        closing_balance = account_opening_balance + total_debit - total_credit

        return {
            'main_account_information':
            {
                'title': 'Journal Entries',
                'account_code': account.code,
                'account_name':account.name,
                'from':self._to_display_date(self.start_date),
                'to':self._to_display_date(self.end_date),
                'company_name': self.company.company_name.title()
            },
            'main_account_balance_information':
            {
                'opening_date':(self._parse_date(self.start_date) - timedelta(days=1)).strftime("%d %b %Y"),
                'opening_balance':account_opening_balance,
                'total_debit':total_debit,
                'total_credit':total_credit,
                'closing_balance':closing_balance
            },
            'journal_lines': journal_lines,

        }
    
    def _get_journal_entry_information(self,journal_entry: JournalEntry):
        """
        Returns the journal entry information with the lines.
        Use this when want to view journal
        """

        try:
            journal_created_by = JournalEntryDraftUpdateInfo.objects.get(journal_entry=journal_entry)
        except:
            journal_created_by = None
        try:
            journal_submitted_by = JournalEntrySubmittedBy.objects.filter(journal_entry=journal_entry).order_by('-submitted_at').first()
        except:
            journal_submitted_by = None

        data = {}
        total_debit = Decimal('0.00')
        total_credit = Decimal('0.00')
        journal_lines = JournalLine.objects.filter(entry=journal_entry).select_related('account','subsidiary_entity','entry','account__parent','cost_center',
                                                                                       'cost_center__cost_center_project')
        for i,line in enumerate(journal_lines):
            data[f"{i+1}"] = {
                'control_head': f"{line.account.parent.name} ({line.account.code})" if line.account.parent else '',
                'account_code': line.account.code,
                'account_name': line.account.name,
                'project':line.cost_center.cost_center_project.project_name if line.cost_center.cost_center_project else '',
                'cost_center': line.cost_center.cost_center_name,
                'particulars': line.description,
                'subsidiary_entity_type':line.subsidiary_entity_type or '',
                'subsidiary_code': line.subsidiary_code or '',
                'subsidiary_name': line.subsidiary_name or '',
                'debit_balance': line.debit,
                'credit_balance': line.credit
            }
            total_debit += line.debit
            total_credit += line.credit

        return {
            'main_account_information':
            {
                'company_name':self.company.company_name,
                'journal_doc_no': journal_entry.doc_no,
                'journal_id':journal_entry.id,
                'title':f"Voucher Type: {journal_entry.journal.name}",
                'date': journal_entry.date.strftime("%d/%m/%Y"),
                'created_by': f"{journal_created_by.drafted_by_user_display_name}" if journal_created_by else '',
                'submitted_by': f"{journal_submitted_by.submitted_by_user_display_name}" if journal_submitted_by else '',
                'narration': journal_entry.narration,
            },
            'journal_lines': data,
            'main_account_balances':
            {
                'total_debit':total_debit,
                'total_credit':total_credit,
                'debit_amount_in_words':num2words(total_debit,lang='en_IN').replace(',', '').title() + " Only",
                'credit_amount_in_words':num2words(total_credit,lang='en_IN').replace(',', '').title(    ) + " Only"
            }

        }

    def _get_immediate_child_account_balances(self, parent_account):
        """
        Per-row balances for the IMMEDIATE children of ``parent_account``.

        Each child's figures are CONSOLIDATED over the child's own subtree, so a
        header child reflects all of its descendants' movement (not just lines
        posted directly to it). Summing the rows therefore reconciles to the
        parent's consolidated total. Deeper levels are not expanded here — the
        caller drills into a child to fetch the next level on demand.
        """
        result = {}
        total_opening_balance = Decimal('0.00')
        total_debit_balance = Decimal('0.00')
        total_credit_balance = Decimal('0.00')
        total_closing_balance = Decimal('0.00')

        children = self._get_base_account_queryset().filter(parent=parent_account)
        for child in children:
            # Consolidate over the child's own subtree (itself + its descendants).
            child_subtree_ids = self._get_all_descendant_ids(child)
            opening_balance = self._calculate_opening_balance(child_subtree_ids)
            total_debit, total_credit = self._calculate_period_movements(child_subtree_ids)
            closing_balance = opening_balance + total_debit - total_credit

            total_opening_balance += opening_balance
            total_debit_balance += total_debit
            total_credit_balance += total_credit
            total_closing_balance += closing_balance

            result[f'{child.code}'] = {
                    'account_information':
                    {
                        'account_pk':child.pk,
                        'account_code': child.code,
                        'account_name': child.name,
                        'child_account_link':self._build_export_link_for_account(child.pk),
                        'child_account_link_ui':self._build_ui_link_for_account(child.pk),
                        'has_children':child.has_children,
                        'journal_lines_link':self._build_export_link_for_journal_lines(child.pk) if not child.has_children else ''

                    },
                    'account_balances_total':
                    {
                        'opening_balance': opening_balance,
                        'total_debit': total_debit,
                        'total_credit': total_credit,
                        'closing_balance': closing_balance,
                    }
                }
        total_balances = {
            'total_opening_balance': total_opening_balance,
            'total_debit_balance': total_debit_balance,
            'total_credit_balance': total_credit_balance,
            'total_closing_balance': total_closing_balance
        }

        return (result,total_balances)
    
    def _build_ui_link_for_account(self, account_id) -> str:
        params = self.request.query_params.copy()

        params['account_id'] = account_id
        if not params.get('company_reference_id'):
            params['company_reference_id'] = self.company.reference_id
        if not params.get('start_date'):
            params['start_date'] = self.start_date
        if not params.get('end_date'):
            params['end_date'] = self.end_date

        if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
            base_link = os.environ.get('DEVELOPMENT_BASE_LINK')
        else:
            base_link = os.environ.get('PRODUCTION_BASE_LINK')
        
        # Build base URL
        # Change to frontend url later
        base_url = f"{base_link}api/accounting/report/movement/export-accounting-movement/"
        
        # Combine URL + params
        return f"{base_url}?{urlencode(params)}"
    
    def _get_report_token(self) -> str:
        """Generate a short-lived report token from the current request JWT."""
        auth_header = self.request.META.get('HTTP_AUTHORIZATION', '')
        if auth_header.startswith('Bearer '):
            jwt = auth_header[7:].strip()
            if jwt:
                return create_report_token(jwt)
        return ''

    def _build_export_link_for_account(self, account_id) -> str:
        """
        Build export link keeping current params but replacing account_id
        """
        params = self.request.query_params.copy()

        params['account_id'] = account_id
        if not params.get('company_reference_id'):
            params['company_reference_id'] = self.company.reference_id
        if not params.get('start_date'):
            params['start_date'] = self.start_date
        if not params.get('end_date'):
            params['end_date'] = self.end_date
        if not params.get('export_type'):
            params['export_type'] = 'pdf'

        report_token = self._get_report_token()
        if report_token:
            params['report_token'] = report_token

        base_url = f"{self.request.scheme}://{self.request.get_host()}/api/accounting/report/movement/export-accounting-movement/"
        return f"{base_url}?{urlencode(params)}"

    def _build_export_link_for_journal_lines(self, account_id) -> str:
        """
        Build export link keeping current params but replacing account_id
        """
        params = self.request.query_params.copy()

        params['account_id'] = account_id
        if not params.get('company_reference_id'):
            params['company_reference_id'] = self.company.reference_id
        if not params.get('start_date'):
            params['start_date'] = self.start_date
        if not params.get('end_date'):
            params['end_date'] = self.end_date
        if not params.get('export_type'):
            params['export_type'] = 'pdf'

        report_token = self._get_report_token()
        if report_token:
            params['report_token'] = report_token

        base_url = f"{self.request.scheme}://{self.request.get_host()}/api/accounting/report/movement/export-accounting-movement/"
        return f"{base_url}?{urlencode(params)}"

    def _build_export_link_for_journal_entry(self, journal_entry_id):
        """
        Build export link keeping current params but replacing account_id with journal_entry_id
        """
        params = self.request.query_params.copy()

        if 'account_id' in params:
            del params['account_id']

        params['journal_entry_id'] = journal_entry_id
        if not params.get('company_reference_id'):
            params['company_reference_id'] = self.company.reference_id
        if not params.get('start_date'):
            params['start_date'] = self.start_date
        if not params.get('end_date'):
            params['end_date'] = self.end_date
        if not params.get('export_type'):
            params['export_type'] = 'pdf'

        report_token = self._get_report_token()
        if report_token:
            params['report_token'] = report_token

        base_url = f"{self.request.scheme}://{self.request.get_host()}/api/accounting/report/movement/journal-entry/export-accounting-movement-journal_entry/"
        return f"{base_url}?{urlencode(params)}"