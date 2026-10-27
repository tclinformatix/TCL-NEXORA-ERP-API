"""
Which GL account a production voucher line uses (see ProductionAccountingConfig for the flow).
Finished goods, co-products and recoverable scrap are stocked at their own item category's
inventory account, exactly like a purchase receipt, so the inventory ↔ GL reconciliation holds.
"""
from django.core.exceptions import ValidationError

from production.production_setup.models import ProductionAccountingConfig


class ProductionAccounts:

    def __init__(self, company):
        self.company = company
        self.config = ProductionAccountingConfig.objects.filter(company=company).first()
        if self.config is None:
            raise ValidationError(
                f'Production accounting is not configured for {company.company_name}. '
                'Complete Production Configuration before posting production documents.')

    def _require(self, value, what):
        if value is None:
            raise ValidationError(f'No {what} is configured. Set it in Production Configuration.')
        return value

    def journal(self):
        return self._require(self.config.production_journal, 'production journal')

    def wip(self):
        return self._require(self.config.wip_account, 'production WIP account')

    def absorbed(self, kind):
        field = {'LABOUR': 'absorbed_labour_account', 'MACHINE': 'absorbed_machine_account',
                 'OVERHEAD': 'absorbed_overhead_account'}[kind]
        return self._require(getattr(self.config, field), f'absorbed {kind.lower()} account')

    def variance(self):
        return self._require(self.config.production_variance_account, 'production variance account')

    def overhead_variance(self):
        return self._require(self.config.overhead_variance_account, 'overhead variance account')

    def scrap_loss(self):
        return self._require(self.config.scrap_loss_account, 'scrap loss account')

    @staticmethod
    def inventory(item):
        category = getattr(getattr(item, 'sub_category', None), 'category', None)
        account = getattr(category, 'inventory_account', None)
        if account is None:
            raise ValidationError(
                f'No inventory account on the category of {getattr(item, "name", "the item")}.')
        return account

    def cost_center(self):
        return self.config.default_cost_center
