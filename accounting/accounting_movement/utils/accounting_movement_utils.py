from accounting.serializers import AccountListSerializer
from ...models import (Account,JournalEntry)
from .account_balance_utils import AccountBalanceUtils
from .company_access import company_record, require_company_access
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.db.models import Exists, OuterRef
from system_manager.utils.user_access_service_utils import UserAccessServiceUtils
from system_manager.utils.metadata_builder import MetadataBuilder

import logging

logger=logging.getLogger(__name__)

class AccountingMovementUtils:

    def __init__(self,request):
        self.request = request
        self.user_access_service_utils = UserAccessServiceUtils(request)

    def utils(self):
        """
        ``?static=true`` -> ``companies``; ``?accounts=true`` -> the accounts a movement
        query can start from (active, with children, at any level; the rows of
        ``fetch-accounts``); ``?account=true`` -> the accounts that have no parent.
        """
        builder = MetadataBuilder(self.request)
        if builder.wants("static"):
            builder.add_companies(self.user_access_service_utils.get_user_company()[1])
        if builder.wants("accounts"):
            company_id = builder.require_accessible_company()
            # ``full_path`` walks the parents, so a few levels are read in the same query.
            queryset = (self._accounts_with_children().filter(company__id=company_id)
                        .select_related("parent__parent__parent").order_by("code", "id"))
            builder.add_page("accounts", queryset,
                             lambda accounts: AccountListSerializer(accounts, many=True).data,
                             ["code", "name"])
        if builder.wants("account"):
            builder.require_accessible_company()
            builder.add_root_account()
        return builder.build()

    @staticmethod
    def _accounts_with_children():
        return Account.objects.filter(Exists(Account.objects.filter(parent=OuterRef("pk"))), is_active=True)

    def fetch_all_accounts_list(self):
        try:
            user_companies = self.user_access_service_utils.get_user_company()[1]
            accounts = self._accounts_with_children().select_related('parent').filter(company__in=user_companies)
            return AccountListSerializer(accounts,many=True).data
        except Exception as e:
            logger.error(
                f"Error fetching all account lists: {str(e)}",
                exc_info=True
            )
            raise

    def fetch_accounting_movement(self):
        """
        Fetches accounting movement information
        """
        try:
            company_id = self.request.query_params.get('company_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',timezone.now().date())
            account_id = self.request.query_params.get('account_id',None)
            
            if not company_id:
                raise ValidationError("Company ID is required")
            require_company_access(self.request, company_id)
            if not account_id:
                raise ValidationError("Account ID is required")
            
            account = company_record(Account, account_id, company_id, "Account")
            if not account.has_children:
                raise ValidationError("Account has no children. Try fetching its journal lines for information")
            if not start_date:
                start_date = account.created_at.date().strftime("%Y-%m-%d")
            
            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
            
            return accounting_balance_utils._get_account_balance_information(account)
        except Exception as e:
            logger.error(
                f"Error fetching accounting movement: {str(e)}",
                exc_info=True
            )
            raise

    def fetch_account_journal_lines(self):
        """
        Fetches the journal lines and total balances
        """
        try:

            company_id = self.request.query_params.get('company_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',timezone.now().date())
            account_id = self.request.query_params.get('account_id',None)

            if not company_id:
                raise ValidationError("Company ID is required")
            require_company_access(self.request, company_id)
            if not start_date:
                raise ValidationError("Start Date is required")
            if not account_id:
                raise ValidationError("Account ID is required")
            
            account = company_record(Account, account_id, company_id, "Account")
            if account.has_children:
                raise ValidationError("Account has children. Try fetching acconting movement first")
            
            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
            
            return accounting_balance_utils._get_account_journal_lines(account)

        except Exception as e:
            logger.error(
                f"Error fetching account journal lines: {str(e)}",
                exc_info=True
            )
            raise

    def fetch_journal_entry_information(self):
        """
        Fetches the journal entry information
        """
        try:
            journal_entry_id = self.request.query_params.get('journal_entry_id',None)
            company_id = self.request.query_params.get('company_id',None)
            start_date = self.request.query_params.get('start_date',None)
            end_date = self.request.query_params.get('end_date',timezone.now().date())
            if not company_id:
                raise ValidationError("Company ID is required")
            require_company_access(self.request, company_id)
            if not start_date:
                raise ValidationError("Start Date is required")
            if not journal_entry_id:
                raise ValidationError("Jounral Entry ID is required")
            
            journl_entry = company_record(JournalEntry, journal_entry_id, company_id, "Journal Entry")

            accounting_balance_utils = AccountBalanceUtils(request=self.request,company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
    
            
            return accounting_balance_utils._get_journal_entry_information(journl_entry)
        except Exception as e:
            logger.error(
                f"Error fetching journal entry information: {str(e)}",
                exc_info=True
            )
            raise

