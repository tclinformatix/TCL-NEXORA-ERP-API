"""
Which GL account a sales voucher line uses. One place, so a delivery, an invoice, a credit note
and a write-off can never disagree about where a customer's receivable or an item's revenue lives.

Resolution order (first one set wins):
    receivable      inter-company due-from (sister-company customer) → customer → customer group
                    → sales config → treasury AR control
    advance         sales config → treasury customer advance
    revenue         inter-company revenue (document level, see document_voucher) → item category
                    → service revenue (service items) → sales config default
    returns         item category → sales config → that line's revenue account
    discount        item category → sales config (None means: net the discount into revenue)
    cost of sales   item category COGS → sales config
    inventory       item category (the same account GRNs and material issues use)
    tax             tax code GL account → the sales config account for that tax type
"""
from django.core.exceptions import ValidationError

from sales.sales_setup.models import SalesAccountingConfig


class SalesAccounts:

    def __init__(self, company):
        self.company = company
        self.config = SalesAccountingConfig.objects.filter(company=company).first()
        if self.config is None:
            raise ValidationError(
                f'Sales accounting is not configured for {company.company_name}. '
                'Complete Sales Configuration before posting sales documents.')
        from accounting.bank_management.models import TreasuryAccountingConfig
        self.treasury = TreasuryAccountingConfig.objects.filter(company=company).first()

    def _require(self, account, what):
        if account is None:
            raise ValidationError(f'No {what} account is configured. Set it in Sales Configuration.')
        return account

    def _config(self, field):
        return getattr(self.config, field, None)

    def _treasury(self, field):
        return getattr(self.treasury, field, None) if self.treasury else None

    def intercompany(self, customer):
        """The active inter-company relation in which ``customer`` is the buyer, or None (memoised)."""
        if customer is None or getattr(customer, 'customer_type', None) != 'INTERCOMPANY':
            return None
        cache = self.__dict__.setdefault('_intercompany', {})
        if customer.pk not in cache:
            from accounting.intercompany.utils.intercompany_service import relation_for_customer
            cache[customer.pk] = relation_for_customer(self.company, customer)
        return cache[customer.pk]

    def receivable(self, customer=None):
        relation = self.intercompany(customer)
        if relation is not None:
            return relation.due_from_account
        group = getattr(customer, 'customer_group', None)
        return self._require(
            getattr(customer, 'ar_account', None) or getattr(group, 'ar_account', None)
            or self._config('ar_account') or self._treasury('default_ar_control'),
            'accounts receivable')

    def advance(self):
        return self._require(
            self._config('customer_advance_account') or self._treasury('customer_advance_account'),
            'customer advance')

    @staticmethod
    def _category(item):
        sub = getattr(item, 'sub_category', None)
        return getattr(sub, 'category', None)

    def revenue(self, item=None):
        category = self._category(item)
        account = getattr(category, 'sales_revenue_account', None)
        if account is None and getattr(item, 'is_service', False):
            account = self._config('service_revenue_account')
        return self._require(account or self._config('default_revenue_account'), 'sales revenue')

    def returns(self, item=None):
        category = self._category(item)
        return (getattr(category, 'sales_return_account', None) or self._config('sales_return_account')
                or self.revenue(item))

    def discount(self, item=None):
        category = self._category(item)
        return getattr(category, 'sales_discount_account', None) or self._config('sales_discount_account')

    def cogs(self, item):
        category = self._category(item)
        return self._require(getattr(category, 'cogs_account', None) or self._config('cogs_account'),
                             f'cost of sales for {getattr(item, "name", "the item")}')

    def inventory(self, item):
        category = self._category(item)
        return self._require(getattr(category, 'inventory_account', None),
                             f'inventory for category {getattr(category, "name", "")}')

    _TAX_FALLBACK = {
        'VAT_OUTPUT': ('output_vat_account', 'output VAT'),
        'VDS_RECEIVABLE': ('vds_receivable_account', 'VDS receivable'),
        'AIT_RECEIVABLE': ('ait_receivable_account', 'AIT receivable'),
    }

    def tax(self, tax_code):
        field, what = self._TAX_FALLBACK.get(tax_code.tax_type, (None, tax_code.code))
        return self._require(tax_code.gl_account or (self._config(field) if field else None), what)

    def journal(self):
        return self._require(self._config('sales_journal'), 'sales journal')

    def delivery_journal(self):
        return self._require(self._config('delivery_journal') or self._config('sales_journal'), 'delivery journal')

    def cost_center(self):
        return self._config('default_cost_center')

    def for_field(self, field, what):
        """Any other configured account by field name, e.g. 'bad_debt_account'."""
        return self._require(self._config(field), what)
