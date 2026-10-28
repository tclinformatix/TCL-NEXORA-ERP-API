"""
Price lists: what an item sells for, to whom, from when, and from what quantity.

A list is scoped to a customer, a customer group, or the whole company, and is one of three kinds:
SALES (what customers pay), TRANSFER (the memo price of supply to the company's own projects —
stored for plant profit reporting, never posted) and INTERCOMPANY (what a sister company pays).

Lists are versioned. A version is edited while DRAFT or REJECTED, goes through the signatory
chain, and only an APPROVED version prices anything. Approving version n+1 supersedes version n.
``sales.pricing.utils.pricing_engine.resolve_price`` is the one place prices are read.
"""
import uuid
from decimal import Decimal

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_master_code

ZERO = Decimal('0')


class PriceListKind(models.TextChoices):
    SALES = 'SALES', 'Sales'
    TRANSFER = 'TRANSFER', 'Internal transfer (own projects)'
    INTERCOMPANY = 'INTERCOMPANY', 'Inter-company'


class PriceListStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    PENDING_APPROVAL = 'PENDING_APPROVAL', 'Pending approval'
    APPROVED = 'APPROVED', 'Approved'
    REJECTED = 'REJECTED', 'Rejected'
    SUPERSEDED = 'SUPERSEDED', 'Superseded'
    ARCHIVED = 'ARCHIVED', 'Archived'


EDITABLE_STATUSES = (PriceListStatus.DRAFT, PriceListStatus.REJECTED)


class PriceList(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='price_lists')
    code = models.CharField(max_length=50, blank=True, help_text='Shared by every version of the list.')
    name = models.CharField(max_length=150)
    kind = models.CharField(max_length=15, choices=PriceListKind.choices, default=PriceListKind.SALES)
    currency = models.ForeignKey(
        'accounting.Currency', null=True, blank=True, on_delete=models.PROTECT, related_name='price_lists',
        help_text='Blank prices in the company base currency.')
    customer = models.ForeignKey(
        'customer_management.Customer', null=True, blank=True, on_delete=models.PROTECT, related_name='price_lists',
        help_text='Only for this customer. Leave customer and group blank for a company-wide list.')
    customer_group = models.ForeignKey(
        'customer_management.CustomerGroup', null=True, blank=True, on_delete=models.PROTECT,
        related_name='price_lists')
    priority = models.PositiveIntegerField(
        default=10, help_text='Lower wins when two approved lists of the same scope both price an item.')
    valid_from = models.DateField()
    valid_to = models.DateField(null=True, blank=True, help_text='Blank = open-ended.')

    version = models.PositiveIntegerField(default=1)
    previous_version = models.OneToOneField(
        'self', null=True, blank=True, on_delete=models.PROTECT, related_name='next_version')
    status = models.CharField(max_length=20, choices=PriceListStatus.choices, default=PriceListStatus.DRAFT)
    notes = models.TextField(blank=True, default='')

    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='approved_price_lists')
    approved_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default='')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_price_lists')
    last_updated_at = models.DateTimeField(auto_now=True)
    last_updated_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='updated_price_lists')

    class Meta:
        verbose_name = 'Price List'
        verbose_name_plural = 'Price Lists'
        ordering = ['code', '-version']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code', 'version'], name='uq_price_list_code_version'),
            models.CheckConstraint(
                condition=models.Q(customer__isnull=True) | models.Q(customer_group__isnull=True),
                name='ck_price_list_one_scope'),
        ]
        indexes = [models.Index(fields=['company', 'kind', 'status'])]

    def __str__(self):
        return f'{self.code} v{self.version} — {self.name}'

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = next_master_code(self.company, 'PRL')
        super().save(*args, **kwargs)

    @property
    def scope(self):
        if self.customer_id:
            return 'customer'
        if self.customer_group_id:
            return 'group'
        return 'company'

    @property
    def is_editable(self):
        return self.status in EDITABLE_STATUSES


class PriceListLine(models.Model):
    """One price for an item in a unit, from ``min_quantity`` upward (a quantity break)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    price_list = models.ForeignKey(PriceList, on_delete=models.CASCADE, related_name='lines')
    item = models.ForeignKey('inventory_management.Item', on_delete=models.PROTECT, related_name='price_list_lines')
    uom = models.ForeignKey(
        'inventory_management.UnitOfMeasure', on_delete=models.PROTECT, related_name='price_list_lines',
        help_text="The unit the price is per. Defaults to the item's sale unit.")
    min_quantity = models.DecimalField(
        max_digits=18, decimal_places=3, default=ZERO, validators=[MinValueValidator(ZERO)],
        help_text='The price applies from this quantity upward. 0 = any quantity.')
    unit_price = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(ZERO)])
    discount_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=ZERO,
        validators=[MinValueValidator(ZERO), MaxValueValidator(Decimal('100'))],
        help_text='Standard discount off this price.')

    class Meta:
        ordering = ['item__name', 'uom_id', 'min_quantity']
        constraints = [
            models.UniqueConstraint(fields=['price_list', 'item', 'uom', 'min_quantity'],
                                    name='uq_price_list_line_break'),
        ]
