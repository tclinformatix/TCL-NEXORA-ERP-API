"""
Tax Management — Tax Code master
================================
A `TaxCode` is the single source of truth for a tax rate, its nature (recoverable
input VAT vs. withholding AIT), and the GL account each tax routes to. Procurement
documents (PO line, Vendor Bill line) reference tax codes; the rate snapshots onto
the document so historical amounts never drift when a code's rate later changes.

Standard international-ERP methodology:
  * VAT_INPUT       — recoverable; debited to its `gl_account` (Input VAT) on the bill.
  * WITHHOLDING_AIT — deducted from the supplier payment; credited to its `gl_account`
                      (AIT / tax-authority payable).
  * VAT_OUTPUT      — charged on a sales invoice; credited to its `gl_account` (Output VAT).
  * VDS_RECEIVABLE / AIT_RECEIVABLE — withheld by the customer; debited to its `gl_account`
                      (a receivable from the tax authority) instead of the customer's AR.

Lives in its own app (`accounting.tax_management`) so its models register under the
`tax_management` app label — FK string refs are `'tax_management.TaxCode'`.
"""

import uuid
from django.db import models

from snapshot.models import CompanyModelSnapShot


class TaxType(models.TextChoices):
    VAT_INPUT = 'VAT_INPUT', 'Input VAT (recoverable)'
    WITHHOLDING_AIT = 'WITHHOLDING_AIT', 'Advance Income Tax (withholding)'
    # Sales side: charged to the customer, or withheld by the customer and claimed back.
    VAT_OUTPUT = 'VAT_OUTPUT', 'Output VAT (charged on sales)'
    VDS_RECEIVABLE = 'VDS_RECEIVABLE', 'VAT Deducted at Source by customer (receivable)'
    AIT_RECEIVABLE = 'AIT_RECEIVABLE', 'AIT Deducted by customer (receivable)'
    OTHER = 'OTHER', 'Other'


# Tax types that belong on customer documents. Purchase-side pickers leave these out.
SALES_TAX_TYPES = (TaxType.VAT_OUTPUT, TaxType.VDS_RECEIVABLE, TaxType.AIT_RECEIVABLE)


class TaxCode(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    company = models.ForeignKey(
        CompanyModelSnapShot, null=False, blank=False,
        on_delete=models.PROTECT,
        related_name='tax_codes',
    )
    code = models.CharField(max_length=30, null=False, blank=False,
                            help_text='Short identifier, e.g. VAT15, AIT5.')
    name = models.CharField(max_length=150, null=False, blank=False)

    tax_type = models.CharField(
        max_length=20, null=False, blank=False,
        choices=TaxType.choices, default=TaxType.VAT_INPUT,
    )
    rate = models.DecimalField(
        max_digits=6, decimal_places=3, default=0,
        help_text='Percentage rate, e.g. 15.000 for 15%.',
    )
    gl_account = models.ForeignKey(
        'accounting.Account', null=True, blank=True,
        on_delete=models.PROTECT,
        related_name='tax_codes',
        help_text='GL account this tax routes to (Input VAT for VAT, AIT payable for withholding).',
    )

    is_withholding = models.BooleanField(
        default=False,
        help_text='Withholding taxes are deducted from the supplier payment (e.g. AIT).',
    )
    is_recoverable = models.BooleanField(
        default=True,
        help_text='Recoverable input taxes (e.g. VAT) are reclaimable, not a cost.',
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Tax Code'
        verbose_name_plural = 'Tax Codes'
        ordering = ['company', 'code']
        constraints = [
            models.UniqueConstraint(fields=['company', 'code'], name='uq_taxcode_company_code'),
        ]
        indexes = [
            models.Index(fields=['company', 'tax_type']),
            models.Index(fields=['company', 'is_active']),
        ]

    def save(self, *args, **kwargs):
        # Keep the boolean flags consistent with the tax type by default.
        if self.tax_type == TaxType.WITHHOLDING_AIT:
            self.is_withholding = True
            self.is_recoverable = False
        elif self.tax_type == TaxType.VAT_INPUT:
            self.is_withholding = False
            self.is_recoverable = True
        elif self.tax_type == TaxType.VAT_OUTPUT:
            self.is_withholding = False
            self.is_recoverable = False
        elif self.tax_type in (TaxType.VDS_RECEIVABLE, TaxType.AIT_RECEIVABLE):
            # Withheld by the customer from what they pay us; we claim it back from the authority.
            self.is_withholding = True
            self.is_recoverable = True
        super().save(*args, **kwargs)

    def __str__(self):
        return f"TaxCode {self.code} ({self.get_tax_type_display()} {self.rate}%)"
