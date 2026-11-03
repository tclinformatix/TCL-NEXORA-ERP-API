"""
Receivables (O-06): what settles a customer's open items.

ARSettlement      one amount set against one open item (a sales invoice or an IPC), from a posted
                  receipt, an order advance, or a VDS/AIT certificate. It carries the voucher that
                  moves the money where needed (advance → AR, one AR account → another, FX
                  difference); a plain receipt-against-invoice match needs none.
WithholdingCertificate
                  VAT (VDS) or income tax (AIT) the customer deducted and certified. Posting it
                  takes the amount off AR into the VDS/AIT receivable and settles the invoices named.
"""
import uuid
from decimal import Decimal

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot
from system_manager.utils.document_number import next_document_no

ZERO = Decimal('0')


class SettlementSource(models.TextChoices):
    RECEIPT = 'RECEIPT', 'Receipt'
    ADVANCE = 'ADVANCE', 'Order advance'
    CERTIFICATE = 'CERTIFICATE', 'Withholding certificate'


class SettlementStatus(models.TextChoices):
    ACTIVE = 'ACTIVE', 'Active'
    REVERSED = 'REVERSED', 'Unallocated'


class ARSettlement(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='ar_settlements')
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT,
                                 related_name='ar_settlements')
    target_content_type = models.ForeignKey('contenttypes.ContentType', on_delete=models.PROTECT, related_name='+')
    target_object_id = models.CharField(max_length=64)
    target_reference = models.CharField(max_length=120, blank=True, default='')
    source = models.CharField(max_length=12, choices=SettlementSource.choices)
    receipt = models.ForeignKey('receipt_management.Receipt', null=True, blank=True, on_delete=models.PROTECT,
                                related_name='ar_settlements')
    order_advance = models.ForeignKey('sales_order.SalesOrderAdvance', null=True, blank=True,
                                      on_delete=models.PROTECT, related_name='settlements')
    certificate = models.ForeignKey('WithholdingCertificate', null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='settlements')
    receipt_allocation = models.OneToOneField(
        'receipt_management.ReceiptAllocation', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='ar_settlement')
    settlement_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=3, help_text='In the open item\'s currency.')
    from_advance = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO,
                                       help_text='Part drawn from the customer-advance balance (reclassed to AR).')
    fx_difference = models.DecimalField(max_digits=18, decimal_places=3, default=ZERO,
                                        help_text='Base-currency gain (+) / loss (−) realised on settlement.')
    journal_entry = models.ForeignKey('accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='+')
    status = models.CharField(max_length=10, choices=SettlementStatus.choices, default=SettlementStatus.ACTIVE)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    reversed_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name='+')
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['settlement_date', 'created_at']
        indexes = [models.Index(fields=['target_content_type', 'target_object_id', 'status']),
                   models.Index(fields=['customer', 'status'])]


class CertificateType(models.TextChoices):
    VDS = 'VDS', 'VAT deducted at source (VDS)'
    AIT = 'AIT', 'Income tax deducted (AIT)'


class CertificateStatus(models.TextChoices):
    DRAFT = 'DRAFT', 'Draft'
    POSTED = 'POSTED', 'Posted'
    CANCELLED = 'CANCELLED', 'Cancelled'
    REVERSED = 'REVERSED', 'Reversed'


class WithholdingCertificate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='withholding_certs')
    document_no = models.CharField(max_length=60, blank=True)
    customer = models.ForeignKey('customer_management.Customer', on_delete=models.PROTECT,
                                 related_name='withholding_certificates')
    certificate_type = models.CharField(max_length=5, choices=CertificateType.choices)
    tax_code = models.ForeignKey('tax_management.TaxCode', null=True, blank=True, on_delete=models.PROTECT,
                                 related_name='+', help_text='Its GL account is used; blank uses Sales Configuration.')
    certificate_no = models.CharField(max_length=80, help_text='Number on the certificate (e.g. Mushak-6.6).')
    certificate_date = models.DateField()
    receipt = models.ForeignKey('receipt_management.Receipt', null=True, blank=True, on_delete=models.PROTECT,
                                related_name='withholding_certificates',
                                help_text='The payment the deduction was taken from, for reference.')
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    allocations = models.JSONField(default=list, blank=True,
                                   help_text='[{invoice, amount}] — what the certificate settles.')
    status = models.CharField(max_length=10, choices=CertificateStatus.choices, default=CertificateStatus.DRAFT)
    journal_entry = models.ForeignKey('accounting.JournalEntry', null=True, blank=True, on_delete=models.PROTECT,
                                      related_name='+')
    notes = models.TextField(blank=True, default='')
    reverse_reason = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name='+')
    posted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name='+')
    posted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-certificate_date', '-created_at']
        constraints = [
            models.UniqueConstraint(fields=['company', 'document_no'], name='uq_withholding_doc_no'),
            models.UniqueConstraint(fields=['customer', 'certificate_type', 'certificate_no'],
                                    name='uq_withholding_certificate_no'),
        ]

    def __str__(self):
        return self.document_no

    def save(self, *args, **kwargs):
        if not self.document_no:
            self.document_no = next_document_no(self.company, 'WHC', self.certificate_date)
        super().save(*args, **kwargs)
