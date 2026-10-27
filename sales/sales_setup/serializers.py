from system_manager.utils.company_config import CompanyConfigSerializer

from sales.sales_setup.models import SalesAccountingConfig


class SalesAccountingConfigSerializer(CompanyConfigSerializer):
    account_groups = {
        'ar_account': ('asset',),
        'customer_advance_account': ('liability',),
        'bad_debt_account': ('expense',),
        'default_revenue_account': ('income',),
        'service_revenue_account': ('income',),
        # Returns and discounts are contra-revenue in some charts, expenses in others.
        'sales_return_account': ('income', 'expense'),
        'sales_discount_account': ('income', 'expense'),
        'cogs_account': ('expense',),
        'deferred_revenue_account': ('liability',),
        'accrued_revenue_account': ('asset',),
        'output_vat_account': ('liability',),
        'vds_receivable_account': ('asset',),
        'ait_receivable_account': ('asset',),
    }

    class Meta:
        model = SalesAccountingConfig
        fields = '__all__'
        read_only_fields = ['company', 'created_at', 'last_updated_at', 'last_updated_by']
