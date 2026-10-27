from system_manager.utils.company_config import CompanyConfigSerializer

from production.production_setup.models import ProductionAccountingConfig


class ProductionAccountingConfigSerializer(CompanyConfigSerializer):
    # Absorption accounts are credited as contra-expense; variances swing either way.
    account_groups = {
        'wip_account': ('asset',),
        'absorbed_labour_account': ('expense', 'income'),
        'absorbed_machine_account': ('expense', 'income'),
        'absorbed_overhead_account': ('expense', 'income'),
        'production_variance_account': ('expense', 'income'),
        'overhead_variance_account': ('expense', 'income'),
        'scrap_loss_account': ('expense',),
    }

    class Meta:
        model = ProductionAccountingConfig
        fields = '__all__'
        read_only_fields = ['company', 'created_at', 'last_updated_at', 'last_updated_by']
