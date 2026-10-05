from typing import Optional
from decimal import Decimal
from rest_framework.exceptions import ValidationError
from django.db.models import Sum,Count

from accounting.constants import BALANCE_STATUSES
from accounting.models import JournalLine,Account
from snapshot.models import CompanyModelSnapShot

from accounting.subsidiary_ledger_management.models import (
    SubsidiaryEntity,
)
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils

import logging

logger = logging.getLogger(__name__)

class SubsidiaryLedgerReportUtils:
    """Utils for Subsidiary Ledger reporting (statement and breakdown)"""

    def __init__(self, request):
        self.request = request

    @property
    def user_handler(self):
        from authentication.user_handler import UserHandler
        return UserHandler(self.request)
    
    @property
    def user_access_service_utils(self):
        return UserAccessServiceUtils(self.request)

    def _get_user_company(self) -> CompanyModelSnapShot:
        """Get the user's company from request"""
        try:
            company = self.user_access_service_utils.get_user_company()[0]
            if not company:
                raise ValidationError("User company not found.")
            return company
        except CompanyModelSnapShot.DoesNotExist:
            raise ValidationError("Active company not found for user.")
        except Exception:
            raise

    def get_subsidiary_ledger_statement(
        self,
        subsidiary_entity_id: str,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        account_id: Optional[str] = None,
        page: int = 1,
        page_size: int = 50
    ):
        """
        Get ledger statement for a specific subsidiary entity.
        Shows all journal lines tagged with this entity, with running balance.
        """
        try:
            company = self._get_user_company()

            # Get the subsidiary entity
            try:
                entity = SubsidiaryEntity.objects.select_related('company').get(
                    id=subsidiary_entity_id,
                    company=company
                )
            except SubsidiaryEntity.DoesNotExist:
                raise ValidationError(f"Subsidiary entity with ID {subsidiary_entity_id} not found.")

            # Base query - balance-bearing journal entries (POSTED + REVERSED, see
            # accounting.constants.BALANCE_STATUSES). REVERSED is included so a reversed
            # voucher and its mirror cancel out in the statement instead of leaving a
            # phantom movement of the reversed amount against the entity.
            lines_query = JournalLine.objects.filter(
                subsidiary_entity=entity,
                entry__status__in=BALANCE_STATUSES,
                entry__company=company
            ).select_related(
                'entry', 'entry__journal', 'account'
            )

            # Apply date filters
            if date_from:
                lines_query = lines_query.filter(entry__date__gte=date_from)
            if date_to:
                lines_query = lines_query.filter(entry__date__lte=date_to)

            # Apply account filter
            if account_id:
                lines_query = lines_query.filter(account_id=account_id)

            # Calculate opening balance (sum of all transactions before date_from)
            opening_balance = Decimal('0.00')
            if date_from:
                opening_lines = JournalLine.objects.filter(
                    subsidiary_entity=entity,
                    entry__status__in=BALANCE_STATUSES,
                    entry__company=company,
                    entry__date__lt=date_from
                )
                if account_id:
                    opening_lines = opening_lines.filter(account_id=account_id)
                
                opening_agg = opening_lines.aggregate(
                    total_debit=Sum('debit'),
                    total_credit=Sum('credit')
                )
                opening_debit = opening_agg['total_debit'] or Decimal('0.00')
                opening_credit = opening_agg['total_credit'] or Decimal('0.00')
                opening_balance = opening_debit - opening_credit

            # Get all lines ordered by date, then doc_no
            all_lines = lines_query.order_by('entry__date', 'entry__doc_no', 'line_no')

            # Calculate totals
            totals = all_lines.aggregate(
                total_debit=Sum('debit'),
                total_credit=Sum('credit')
            )
            total_debit = totals['total_debit'] or Decimal('0.00')
            total_credit = totals['total_credit'] or Decimal('0.00')
            closing_balance = opening_balance + total_debit - total_credit

            # Pagination
            total_count = all_lines.count()
            start_idx = (page - 1) * page_size
            end_idx = start_idx + page_size
            paginated_lines = all_lines[start_idx:end_idx]

            # Build transaction list with running balance
            transactions = []
            
            # Calculate running balance up to the start of this page
            if start_idx > 0:
                prior_lines = all_lines[:start_idx]
                prior_agg = prior_lines.aggregate(
                    prior_debit=Sum('debit'),
                    prior_credit=Sum('credit')
                )
                prior_debit = prior_agg['prior_debit'] or Decimal('0.00')
                prior_credit = prior_agg['prior_credit'] or Decimal('0.00')
                running_balance = opening_balance + prior_debit - prior_credit
            else:
                running_balance = opening_balance

            for line in paginated_lines:
                running_balance = running_balance + line.debit - line.credit
                transactions.append({
                    'date': line.entry.date,
                    'doc_no': line.entry.doc_no or '',
                    'journal_entry_id': line.entry.id,
                    'journal_name': line.entry.journal.name if line.entry.journal else '',
                    'reference': line.entry.reference,
                    'description': line.description,
                    'account_code': line.account.code,
                    'account_name': line.account.name,
                    'debit': line.debit,
                    'credit': line.credit,
                    'running_balance': running_balance,
                })

            return {
                'subsidiary_entity_id': entity.id,
                'entity_type': entity.entity_type,
                'entity_code': entity.code or '',
                'entity_name': entity.display_name or '',
                'company_name': company.company_name,
                'date_from': date_from,
                'date_to': date_to,
                'account_filter': account_id,
                'opening_balance': opening_balance,
                'total_debit': total_debit,
                'total_credit': total_credit,
                'closing_balance': closing_balance,
                'transactions': transactions,
                'transaction_count': total_count,
                'pagination': {
                    'page': page,
                    'page_size': page_size,
                    'total_pages': (total_count + page_size - 1) // page_size if page_size > 0 else 0,
                    'total_count': total_count,
                }
            }

        except ValidationError:
            raise
        except Exception:
            logger.error(f"Error generating subsidiary ledger statement for {subsidiary_entity_id}", exc_info=True)
            raise

    def get_account_breakdown(
        self,
        account_id: str,
        date_from: Optional[str] = None,
        date_to: Optional[str] = None,
        entity_type: Optional[str] = None
    ):
        """
        Get account breakdown grouped by subsidiary entity.
        Shows totals per entity within date range.
        """
        try:
            company = self._get_user_company()

            # Get the account
            try:
                account = Account.objects.get(id=account_id, company=company)
            except Account.DoesNotExist:
                raise ValidationError(f"Account with ID {account_id} not found.")

            # Base query - balance-bearing journal entries with a subsidiary entity. Must
            # match the control account's own balance (AccountBalanceUtils), or the
            # per-entity breakdown would not sum to it whenever a voucher was reversed.
            lines_query = JournalLine.objects.filter(
                account=account,
                entry__status__in=BALANCE_STATUSES,
                entry__company=company,
                subsidiary_entity__isnull=False
            ).select_related('subsidiary_entity')

            # Apply date filters
            if date_from:
                lines_query = lines_query.filter(entry__date__gte=date_from)
            if date_to:
                lines_query = lines_query.filter(entry__date__lte=date_to)

            # Apply entity type filter
            if entity_type:
                lines_query = lines_query.filter(subsidiary_entity__entity_type=entity_type)

            # Aggregate by subsidiary entity
            breakdown_data = lines_query.values(
                'subsidiary_entity__id',
                'subsidiary_entity__entity_type',
                'subsidiary_entity__code',
                'subsidiary_entity__display_name',
            ).annotate(
                total_debit=Sum('debit'),
                total_credit=Sum('credit'),
                transaction_count=Count('id')
            ).order_by('subsidiary_entity__entity_type', 'subsidiary_entity__code')

            # Build breakdown list
            breakdown = []
            grand_total_debit = Decimal('0.00')
            grand_total_credit = Decimal('0.00')

            for item in breakdown_data:
                debit = item['total_debit'] or Decimal('0.00')
                credit = item['total_credit'] or Decimal('0.00')
                net_balance = debit - credit
                
                grand_total_debit += debit
                grand_total_credit += credit

                breakdown.append({
                    'subsidiary_entity_id': item['subsidiary_entity__id'],
                    'entity_type': item['subsidiary_entity__entity_type'],
                    'entity_code': item['subsidiary_entity__code'] or '',
                    'entity_name': item['subsidiary_entity__display_name'] or '',
                    'total_debit': debit,
                    'total_credit': credit,
                    'net_balance': net_balance,
                    'transaction_count': item['transaction_count'],
                })

            return {
                'account_id': account.id,
                'account_code': account.code,
                'account_name': account.name,
                'account_type': account.account_type,
                'company_name': company.company_name,
                'date_from': date_from,
                'date_to': date_to,
                'total_debit': grand_total_debit,
                'total_credit': grand_total_credit,
                'net_balance': grand_total_debit - grand_total_credit,
                'breakdown': breakdown,
                'entity_count': len(breakdown),
            }

        except ValidationError:
            raise
        except Exception:
            logger.error(f"Error generating account breakdown for {account_id}", exc_info=True)
            raise
