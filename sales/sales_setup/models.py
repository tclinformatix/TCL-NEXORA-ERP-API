"""
Sales accounting configuration — one row per company.

Every sales voucher resolves its accounts through ``sales.sales_setup.utils.sales_accounts`` in a
fixed order: the document's own party or item category first, then this configuration, then the
treasury configuration that receipts already use (so a company that collects from customers today
does not have to re-enter its AR control account to start invoicing).
"""
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class CreditCheckMode(models.TextChoices):
    NONE = 'NONE', 'No credit check'
    WARN = 'WARN', 'Warn and continue'
    BLOCK = 'BLOCK', 'Block until released'


class InvoicePolicy(models.TextChoices):
    ON_DELIVERY = 'ON_DELIVERY', 'Invoice what has been delivered'
    ON_ORDER = 'ON_ORDER', 'Invoice what has been ordered'


def _account(related_name, help_text):
    return models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT,
        related_name=related_name, help_text=help_text,
    )


class SalesAccountingConfig(models.Model):
    company = models.OneToOneField(
        CompanyModelSnapShot, on_delete=models.PROTECT, related_name='sales_accounting_config')

    sales_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT, related_name='sales_config_sales',
        help_text='SALES journal for invoices, credit/debit notes, write-offs and revenue runs.')
    delivery_journal = models.ForeignKey(
        'accounting.Journal', null=True, blank=True, on_delete=models.PROTECT, related_name='sales_config_delivery',
        help_text='Journal for the cost-of-sales voucher of a delivery or return. Blank uses the sales journal.')

    ar_account = _account('sales_config_ar', 'Trade receivables control (ASSET). Blank uses the treasury AR control.')
    customer_advance_account = _account(
        'sales_config_advance', 'Customer advances (LIABILITY). Blank uses the treasury customer advance account.')
    default_revenue_account = _account('sales_config_revenue', 'Revenue for goods whose category has none (INCOME).')
    service_revenue_account = _account('sales_config_service_revenue', 'Revenue for service items (INCOME).')
    sales_return_account = _account('sales_config_returns', 'Sales returns & allowances, contra revenue.')
    sales_discount_account = _account(
        'sales_config_discount', 'Discount allowed. Blank nets discounts into revenue.')
    cogs_account = _account('sales_config_cogs', 'Cost of sales for categories with no COGS account (EXPENSE).')
    output_vat_account = _account('sales_config_output_vat', 'Output VAT payable when the tax code has no GL account.')
    vds_receivable_account = _account('sales_config_vds', 'VAT deducted at source by customers (ASSET).')
    ait_receivable_account = _account('sales_config_ait', 'AIT deducted by customers (ASSET).')
    deferred_revenue_account = _account('sales_config_deferred', 'Revenue billed but not yet earned (LIABILITY).')
    accrued_revenue_account = _account('sales_config_accrued', 'Revenue earned but not yet billed (ASSET).')
    bad_debt_account = _account('sales_config_bad_debt', 'Bad debt / write-off expense.')
    default_cost_center = models.ForeignKey(
        'cost_center.CostCenter', null=True, blank=True, on_delete=models.PROTECT,
        related_name='sales_config_default', help_text='Cost center for sales vouchers with no better dimension.')

    credit_check_mode = models.CharField(
        max_length=10, choices=CreditCheckMode.choices, default=CreditCheckMode.BLOCK)
    invoice_policy = models.CharField(
        max_length=15, choices=InvoicePolicy.choices, default=InvoicePolicy.ON_DELIVERY,
        help_text='Goods lines: whether an invoice may bill ahead of delivery.')
    vat_registration_no = models.CharField(
        max_length=30, blank=True, default='', help_text='Seller BIN printed on the Mushak-6.3 tax invoice.')
    vat_registered_address = models.TextField(
        blank=True, default='', help_text='Address as on the VAT registration. Blank uses the company address.')
    quotation_validity_days = models.PositiveIntegerField(default=30)
    max_discount_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=100,
        help_text='Largest line discount anyone may give without the override permission.')

    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_sales_configs')

    class Meta:
        verbose_name = 'Sales Accounting Configuration'
        verbose_name_plural = 'Sales Accounting Configurations'

    def __str__(self):
        return f'Sales config — {self.company}'

    ACCOUNT_FIELDS = (
        'ar_account', 'customer_advance_account', 'default_revenue_account', 'service_revenue_account',
        'sales_return_account', 'sales_discount_account', 'cogs_account', 'output_vat_account',
        'vds_receivable_account', 'ait_receivable_account', 'deferred_revenue_account',
        'accrued_revenue_account', 'bad_debt_account',
    )
