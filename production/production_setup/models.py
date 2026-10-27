"""
Production accounting configuration — one row per company.

Components leave stock into ``wip_account``; conversion (labour, machine, overhead) is charged to
WIP at work-center rates against the matching *absorbed* account; finished goods come out of WIP
into their own item category's inventory account. Whatever WIP is left when an order closes goes to
``production_variance_account``; the month-end gap between overhead charged and overhead actually
spent goes to ``overhead_variance_account``.
"""
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class CoProductCostMethod(models.TextChoices):
    BOM_SHARE = 'BOM_SHARE', 'Cost share set on the BOM'
    QUANTITY = 'QUANTITY', 'In proportion to quantity'


def _account(related_name, help_text):
    return models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name=related_name, help_text=help_text,
    )


class ProductionAccountingConfig(models.Model):
    company = models.OneToOneField(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='production_accounting_config')

    production_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_journal', help_text='Journal for every production voucher.')
    wip_account = _account('production_config_wip', 'Production work in progress (ASSET).')
    absorbed_labour_account = _account(
        'production_config_absorbed_labour', 'Labour charged to production at standard rates (contra expense).')
    absorbed_machine_account = _account(
        'production_config_absorbed_machine', 'Machine time charged to production (contra expense).')
    absorbed_overhead_account = _account(
        'production_config_absorbed_overhead', 'Plant overhead charged to production (contra expense).')
    production_variance_account = _account(
        'production_config_variance', 'WIP left over when an order is closed (usage / yield variance).')
    overhead_variance_account = _account(
        'production_config_overhead_variance', 'Under/over absorbed overhead at the period true-up.')
    scrap_loss_account = _account(
        'production_config_scrap', 'Normal loss written off when a receipt reports unrecoverable scrap.')

    default_plant_warehouse = models.ForeignKey(
        'warehouse_management.Warehouse', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_default')
    default_cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT,
        related_name='production_config_default')
    co_product_cost_method = models.CharField(
        max_length=15, choices=CoProductCostMethod.choices, default=CoProductCostMethod.BOM_SHARE)
    allow_over_production_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=10,
        help_text='How far output may exceed the order quantity before a receipt is refused.')

    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
        related_name='updated_production_configs')

    class Meta:
        verbose_name = 'Production Accounting Configuration'
        verbose_name_plural = 'Production Accounting Configurations'

    def __str__(self):
        return f'Production config — {self.company}'

    ACCOUNT_FIELDS = (
        'wip_account', 'absorbed_labour_account', 'absorbed_machine_account', 'absorbed_overhead_account',
        'production_variance_account', 'overhead_variance_account', 'scrap_loss_account',
    )
