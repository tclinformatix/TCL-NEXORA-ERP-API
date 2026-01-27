from decimal import Decimal
from datetime import date
from typing import Optional, Dict, Any, Set

from django.db.models import Sum, DecimalField
from django.db.models.functions import Coalesce
from accounting.models import Account
from accounting.models import JournalLine
from snapshot.models import CompanyModelSnapShot


class AccountBalanceUtils:
    """
    Utils to calculate hierarchical account balances.
    
    Calculation Logic:
    - Opening Balance: Sum of (debit - credit) for POSTED entries before start_date
    - Period Debit: Sum of debits within date range for POSTED entries
    - Period Credit: Sum of credits within date range for POSTED entries
    - Closing Balance: Opening Balance + Total Debit - Total Credit
    
    Balance Aggregation:
    - Each account's balance includes transactions from itself AND all descendants
    - Only POSTED journal entries are considered
    """
    
    POSTED_STATUS = 'POSTED'
    
    def __init__(self, company_id, start_date: date, end_date: date,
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
        self.company = CompanyModelSnapShot.objects.get(reference_id=company_id)
        self.start_date = start_date
        self.end_date = end_date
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
        )
    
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
        return descendant_ids
    
    def _get_posted_journal_line_querysets(self, account_ids: Set[int]):
        """
        Get base queryset for posted journal lines for given accounts.
        """
        
        return JournalLine.objects.select_related('entry','subsidiary_entity').filter(
            entry__company=self.company,
            entry__status=self.POSTED_STATUS,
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
    
    def _get_posted_journal_lines(self,account):
        """
        Returns the journal lines in details for an account
        """
        data = {}
        journal_lines = self._get_posted_journal_line_querysets({account.id}).filter(
            entry__date__gte=self.start_date,
            entry__date__lte=self.end_date,
        ).order_by('entry__date')
        for line in journal_lines:
            temp_dictionary = {
                'description':line.description,
                'debit_balance': line.debit,
                'credit_balance': line.credit,
                }
            if line.subsidiary_entity:
                temp_dictionary['subsidiary_entity_type'] = line.subsidiary_entity_type
                temp_dictionary['subsidiary_code'] = line.subsidiary_code
                temp_dictionary['subsidiary_name'] = line.subsidiary_name
            data[f"{line.entry.date.day}-{line.entry.date.month}-{line.entry.date.year}"] = temp_dictionary
        return data
    
    def _get_account_balance_information(self, account, include_journal_lines=False) -> Dict[str, Any]:
        """
        Get balance for a single account including all its descendants.
        """
        # Get all descendant IDs (including self)
        descendant_ids = self._get_all_descendant_ids(account)
        
        # Calculate balances
        opening_balance = self._calculate_opening_balance(descendant_ids)
        total_debit, total_credit = self._calculate_period_movements(descendant_ids)
        closing_balance = opening_balance + total_debit - total_credit

        if include_journal_lines:
            journal_lines = self._get_posted_journal_lines(account)
        
        return {
            'account_information':
                {
                    'account_id': str(account.id),
                    'account_code': account.code,
                    'account_name': account.name,
                    'account_type': account.account_type,
                    'is_header': account.is_header,
                    'is_active': account.is_active,
                },
            'account_balances':
                {
                    'normal_balance': account.normal_balance,
                    'opening_balance': opening_balance,
                    'total_debit': total_debit,
                    'total_credit': total_credit,
                    'closing_balance': closing_balance,
                },
            'account_journal_lines': journal_lines if include_journal_lines else None
        }
    
    def get_children_balances(self, parent_account_id: Optional[str] = None) -> Dict[str, Any]:
        """
        Get balances for immediate children of the given account.
        
        Args:
            parent_account_id: ID of the parent account. 
                              If None, returns root-level accounts.
        
        Returns:
            Dictionary containing:
            - parent: Parent account balance data (None for root level)
            - children: List of immediate children with their balances
            - summary: Aggregated totals
        """
        
        parent_account = None
        parent_data = None
        
        if parent_account_id:
            try:
                parent_account = self._get_base_account_queryset().get(id=parent_account_id)
                parent_data = self._get_account_balance_information(parent_account)['account_balances']
            except Account.DoesNotExist:
                raise ValueError(f"Account with ID {parent_account_id} not found")
        
        # Get immediate children
        if parent_account:
            children_qs = self._get_base_account_queryset().filter(
                parent=parent_account
            ).order_by('code')
        else:
            # Root level accounts (no parent)
            children_qs = self._get_base_account_queryset().filter(
                parent__isnull=True
            ).order_by('code')
        
        children_data = []
        summary = {
            'total_opening_balance': Decimal('0.00'),
            'total_debit': Decimal('0.00'),
            'total_credit': Decimal('0.00'),
            'total_closing_balance': Decimal('0.00'),
        }
        
        for child in children_qs:
            child_balance = self._get_account_balance_information(child)['account_balances']
            children_data.append(child_balance)
            
            # Aggregate summary
            summary['total_opening_balance'] += child_balance['opening_balance']
            summary['total_debit'] += child_balance['total_debit']
            summary['total_credit'] += child_balance['total_credit']
            summary['total_closing_balance'] += child_balance['closing_balance']
        
        return {
            'parent': parent_data,
            'children': children_data,
            'summary': {
                'total_opening_balance': summary['total_opening_balance'],
                'total_debit': summary['total_debit'],
                'total_credit': summary['total_credit'],
                'total_closing_balance': summary['total_closing_balance'],
                'children_count': len(children_data),
            },
            'query_params': {
                'start_date': self.start_date.isoformat(),
                'end_date': self.end_date.isoformat(),
                'coa_entity_type': self.coa_entity_type,
                'coa_entity_id': self.coa_entity_id,
                'reference_id': self.reference_id,
            }
        }
    
    def get_single_account_balance(self, account_id: str) -> Dict[str, Any]:
        """
        Get balance for a single account (with its descendants aggregated).
        
        Args:
            account_id: ID of the account
            
        Returns:
            Dictionary containing account balance data
        """
        
        try:
            account = self._get_base_account_queryset().get(id=account_id)
        except Account.DoesNotExist:
            raise ValueError(f"Account with ID {account_id} not found")
        
        balance_data = self._get_account_balance_information(account)['account_balances']
        
        return {
            'account': balance_data,
            'query_params': {
                'start_date': self.start_date.isoformat(),
                'end_date': self.end_date.isoformat(),
                'coa_entity_type': self.coa_entity_type,
                'coa_entity_id': self.coa_entity_id,
                'reference_id': self.reference_id,
            }
        }


class AccountBalanceUtilsFast(AccountBalanceUtils):
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._balance_cache: Dict[int, Dict[str, Decimal]] = {}
        self._prefetched = False
    
    def _prefetch_all_balances(self):
        """
        Prefetch all account balances in bulk queries.
        """
        if self._prefetched:
            return
        
        # Get all accounts in this COA context
        all_accounts = list(self._get_base_account_queryset().values_list('id', flat=True))
        
        # Opening balances (before start_date)
        opening_qs = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=self.POSTED_STATUS,
            entry__date__lt=self.start_date,
            account_id__in=all_accounts,
        ).values('account_id').annotate(
            total_debit=Coalesce(Sum('debit'), Decimal('0.00'), output_field=DecimalField()),
            total_credit=Coalesce(Sum('credit'), Decimal('0.00'), output_field=DecimalField()),
        )
        
        # Period movements (within date range)
        period_qs = JournalLine.objects.filter(
            entry__company=self.company,
            entry__status=self.POSTED_STATUS,
            entry__date__gte=self.start_date,
            entry__date__lte=self.end_date,
            account_id__in=all_accounts,
        ).values('account_id').annotate(
            total_debit=Coalesce(Sum('debit'), Decimal('0.00'), output_field=DecimalField()),
            total_credit=Coalesce(Sum('credit'), Decimal('0.00'), output_field=DecimalField()),
        )
        
        # Initialize cache with zeros
        for acc_id in all_accounts:
            self._balance_cache[acc_id] = {
                'opening_debit': Decimal('0.00'),
                'opening_credit': Decimal('0.00'),
                'period_debit': Decimal('0.00'),
                'period_credit': Decimal('0.00'),
            }
        
        # Fill opening balances
        for row in opening_qs:
            acc_id = row['account_id']
            if acc_id in self._balance_cache:
                self._balance_cache[acc_id]['opening_debit'] = row['total_debit']
                self._balance_cache[acc_id]['opening_credit'] = row['total_credit']
        
        # Fill period movements
        for row in period_qs:
            acc_id = row['account_id']
            if acc_id in self._balance_cache:
                self._balance_cache[acc_id]['period_debit'] = row['total_debit']
                self._balance_cache[acc_id]['period_credit'] = row['total_credit']
        
        self._prefetched = True
    
    def _calculate_opening_balance(self, account_ids: Set[int]) -> Decimal:
        """Calculate opening balance from cache."""
        self._prefetch_all_balances()
        
        total = Decimal('0.00')
        for acc_id in account_ids:
            if acc_id in self._balance_cache:
                cache = self._balance_cache[acc_id]
                total += cache['opening_debit'] - cache['opening_credit']
        return total
    
    def _calculate_period_movements(self, account_ids: Set[int]) -> tuple:
        """Calculate period movements from cache."""
        self._prefetch_all_balances()
        
        total_debit = Decimal('0.00')
        total_credit = Decimal('0.00')
        
        for acc_id in account_ids:
            if acc_id in self._balance_cache:
                cache = self._balance_cache[acc_id]
                total_debit += cache['period_debit']
                total_credit += cache['period_credit']
        
        return total_debit, total_credit