"""
Abstract header and line shared by every priced sales document (quotation, sales order, and later
invoice and credit note). Totals are stored on both so lists, reports and credit exposure read
columns instead of recomputing; ``sales.common.document_service.apply_lines`` is what fills them.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot

ZERO = Decimal('0')
PERCENT = [MinValueValidator(ZERO), MaxValueValidator(Decimal('100'))]


def _money(**kwargs):
    return models.DecimalField(max_digits=18, decimal_places=3, default=ZERO, **kwargs)


class SalesDocument(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='%(class)ss')
    customer = models.ForeignKey(
        'customer_management.Customer', on_delete=models.PROTECT, related_name='%(class)ss')
    document_date = models.DateField()
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Blank = company base currency.')
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=6, default=Decimal('1'), validators=[MinValueValidator(Decimal('0.000001'))],
        help_text='Base currency per unit of the document currency.')
    price_list = models.ForeignKey(
        'pricing.PriceList', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
        help_text='Price from this list only. Blank resolves the best list for the customer.')
    payment_term = models.ForeignKey(
        'customer_management.PaymentTerm', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    salesperson = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    ship_to = models.ForeignKey(
        'customer_management.CustomerAddress', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    customer_reference = models.CharField(max_length=120, blank=True, default='', help_text="Customer's PO / ref.")

    header_discount_percent = models.DecimalField(max_digits=6, decimal_places=3, default=ZERO, validators=PERCENT)
    header_discount_amount = _money(validators=[MinValueValidator(ZERO)])
    gross_amount = _money()
    discount_amount = _money()
    net_amount = _money(help_text='Taxable value after all discounts.')
    tax_amount = _money()
    grand_total = _money()

    notes = models.TextField(blank=True, default='')
    terms = models.TextField(blank=True, default='', help_text='Terms and conditions printed on the document.')

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='+')

    PRICE_LIST_KIND = 'SALES'

    class Meta:
        abstract = True

    @property
    def base_total(self):
        return (self.grand_total or ZERO) * (self.exchange_rate or Decimal('1'))


class SalesDocumentLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    line_no = models.PositiveIntegerField(default=1)
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='+')
    description = models.CharField(max_length=255, blank=True, default='')
    uom = models.ForeignKey('inventory_management.UnitOfMeasure', on_delete=models.PROTECT, related_name='+')
    quantity = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    unit_price = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(ZERO)])
    price_source = models.CharField(
        max_length=10, default='manual', help_text='customer | group | company | explicit | manual')
    price_list = models.ForeignKey(
        'pricing.PriceList', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    discount_percent = models.DecimalField(max_digits=6, decimal_places=3, default=ZERO, validators=PERCENT)
    discount_amount = _money(validators=[MinValueValidator(ZERO)], help_text='Overrides the percentage when set.')
    tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    tax_rate = models.DecimalField(max_digits=6, decimal_places=3, default=ZERO)

    gross_amount = _money()
    line_discount = _money()
    header_discount = _money()
    net_amount = _money()
    tax_amount = _money()
    line_total = _money()

    class Meta:
        abstract = True
        ordering = ['line_no']
