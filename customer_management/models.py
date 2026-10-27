"""
Customer master: who we sell to, on what terms, and how much credit they get.

A Customer is the sell-side twin of supplier_management.Vendor. Saving one creates its CUSTOMER
SubsidiaryEntity (accounting.subsidiary_ledger_management.signals), so every receivable, advance
and receipt line can be tagged with the customer and AR is readable per customer from the GL.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_master_code

ZERO = Decimal('0')


class PaymentTerm(models.Model):
    """
    When an invoice falls due. ``due_days`` after the invoice date, unless instalments are set,
    in which case each instalment is ``percent`` of the invoice due ``due_days`` after it.
    """
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='payment_terms')
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default='')
    due_days = models.PositiveIntegerField(default=0, help_text='0 = due on the invoice date.')
    discount_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=ZERO,
        validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('100'))],
        help_text='Early-payment discount offered, e.g. 2 for "2/10 net 30".')
    discount_days = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_payment_terms')

    class Meta:
        ordering = ['due_days', 'code']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='uq_payment_term_code')]

    def __str__(self):
        return f'{self.code} — {self.name}'


class PaymentTermInstallment(models.Model):
    term = models.ForeignKey(PaymentTerm, on_delete=models.CASCADE, related_name='installments')
    sequence = models.PositiveIntegerField(default=1)
    percent = models.DecimalField(
        max_digits=6, decimal_places=3,
        validators=[MinValueValidator(Decimal('0.001')), MaxValueValidator(Decimal('100'))])
    due_days = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ['sequence']


class CustomerGroup(models.Model):
    """Segment of customers sharing defaults (terms, receivable account, later the price list)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='customer_groups')
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default='')
    default_payment_term = models.ForeignKey(
        PaymentTerm, null=True, blank=True, on_delete=models.PROTECT, related_name='customer_groups')
    ar_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT, related_name='customer_groups',
        help_text='Receivable control for this group. Blank uses the sales configuration.')
    default_credit_limit = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [models.UniqueConstraint(fields=['company', 'code'], name='uq_customer_group_code')]

    def __str__(self):
        return self.name


class CustomerType(models.TextChoices):
    COMPANY = 'COMPANY', 'Company'
    INDIVIDUAL = 'INDIVIDUAL', 'Individual'
    GOVERNMENT = 'GOVERNMENT', 'Government / Public body'
    INTERCOMPANY = 'INTERCOMPANY', 'Sister concern (inter-company)'
    WALK_IN = 'WALK_IN', 'Walk-in / Cash customer'


class Customer(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='customers')
    customer_code = models.CharField(max_length=50, blank=True)
    customer_name = models.CharField(max_length=200)
    trade_name = models.CharField(max_length=200, blank=True, default='')
    customer_type = models.CharField(max_length=20, choices=CustomerType.choices, default=CustomerType.COMPANY)
    customer_group = models.ForeignKey(
        CustomerGroup, null=True, blank=True, on_delete=models.PROTECT, related_name='customers')

    contact_no = models.CharField(max_length=30, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    website = models.CharField(max_length=200, blank=True, default='')
    tin_no = models.CharField(max_length=50, blank=True, default='')
    bin_no = models.CharField(max_length=50, blank=True, default='', help_text='VAT registration (BIN).')
    trade_license_no = models.CharField(max_length=80, blank=True, default='')

    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='customers',
        help_text='Billing currency. Blank bills in the company base currency.')
    salesperson = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='customers_handled')
    payment_term = models.ForeignKey(
        PaymentTerm, null=True, blank=True, on_delete=models.PROTECT, related_name='customers',
        help_text="Blank uses the group's term, else payment is due on the invoice date.")
    default_tax_code = models.ForeignKey(
        'tax_management.TaxCode', null=True, blank=True, on_delete=models.PROTECT, related_name='customers')
    vds_applicable = models.BooleanField(
        default=False, help_text='The customer deducts VAT at source (VDS) from what it pays.')
    ait_applicable = models.BooleanField(default=False, help_text='The customer deducts AIT from what it pays.')

    credit_limit = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, help_text='0 = no credit; sales are cash / advance only.')
    credit_hold = models.BooleanField(default=False)
    credit_hold_reason = models.CharField(max_length=255, blank=True, default='')
    ar_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True, on_delete=models.PROTECT, related_name='customers',
        help_text='Overrides the group / configured receivable account.')
    intercompany_company = models.ForeignKey(
        CompanyModelSnapShot, null=True, blank=True, on_delete=models.PROTECT, related_name='as_intercompany_customer',
        help_text='For an INTERCOMPANY customer: the sister company this record represents.')

    notes = models.TextField(blank=True, default='')
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_customers')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_customers')

    class Meta:
        verbose_name = 'Customer'
        verbose_name_plural = 'Customers'
        ordering = ['customer_name']
        constraints = [
            models.UniqueConstraint(fields=['company', 'customer_code'], name='uq_customer_code_per_company'),
        ]
        indexes = [
            models.Index(fields=['company', 'is_active']),
            models.Index(fields=['company', 'customer_name']),
        ]

    def __str__(self):
        return f'{self.customer_code} — {self.customer_name}'

    def save(self, *args, **kwargs):
        if not self.customer_code:
            self.customer_code = next_master_code(self.company, 'CUS')
        super().save(*args, **kwargs)

    @property
    def effective_payment_term(self):
        return self.payment_term or getattr(self.customer_group, 'default_payment_term', None)


class CustomerContact(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='contacts')
    name = models.CharField(max_length=150)
    designation = models.CharField(max_length=100, blank=True, default='')
    phone = models.CharField(max_length=30, blank=True, default='')
    email = models.EmailField(blank=True, default='')
    is_primary = models.BooleanField(default=False)

    class Meta:
        ordering = ['-is_primary', 'name']


class AddressType(models.TextChoices):
    BILLING = 'BILLING', 'Billing'
    SHIPPING = 'SHIPPING', 'Shipping'
    SITE = 'SITE', 'Delivery site'


class CustomerAddress(models.Model):
    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name='addresses')
    address_type = models.CharField(max_length=10, choices=AddressType.choices, default=AddressType.BILLING)
    label = models.CharField(max_length=120, blank=True, default='')
    address_line = models.TextField()
    city = models.CharField(max_length=100, blank=True, default='')
    district = models.CharField(max_length=100, blank=True, default='')
    country = models.CharField(max_length=100, blank=True, default='Bangladesh')
    project = models.ForeignKey(
        'project_management.Project', null=True, blank=True, on_delete=models.PROTECT,
        related_name='customer_sites', help_text='The project this delivery site belongs to, if any.')
    contact_person = models.CharField(max_length=150, blank=True, default='')
    contact_phone = models.CharField(max_length=30, blank=True, default='')
    is_default = models.BooleanField(default=False)

    class Meta:
        ordering = ['address_type', '-is_default', 'label']

    def __str__(self):
        return self.label or self.address_line[:60]
