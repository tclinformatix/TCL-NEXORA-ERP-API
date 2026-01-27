from accounting.serializers import AccountListSerializer
from accounting.accounts.utility_funcs.account_funcs import AccountingUtils
from ...models import Account
from .account_balance_utils import AccountBalanceUtils
from django.core.exceptions import ValidationError
from django.utils import timezone

import logging

logger=logging.getLogger(__name__)

class AccountingMovementUtils:

    def __init__(self,request):
        self.request = request
        self.accounting_utils = AccountingUtils(request)

    def fetch_all_accounts_list(self):
        try:
            user_companies = self.accounting_utils.get_user_company()[1]
            accounts = Account.objects.filter(company__in=user_companies,is_active=True)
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
            include_journal_lines = self.request.query_params.get('include_journal_lines',False)

            if include_journal_lines == 'true':
                include_journal_lines = True
            else:
                include_journal_lines = False
            if not company_id:
                raise ValidationError("Company ID is required")
            if not start_date:
                raise ValidationError("Start Date is required")
            if not account_id:
                raise ValidationError("Account ID is required")
            account = Account.objects.get(id=account_id)
            accounting_balance_utils = AccountBalanceUtils(company_id=company_id,
                                                           start_date=start_date,
                                                           end_date=end_date)
            
            return accounting_balance_utils._get_account_balance_information(account,include_journal_lines)

        except Exception as e:
            logger.error(
                f"Error fetching accounting movement: {str(e)}",
                exc_info=True
            )
            raise

