import uuid
from decimal import Decimal

from django.db import models
from django.core.validators import MinValueValidator

from accounting.models import Account, Currency, JournalEntry
from accounting.bank_management.models import BankAccount, BankTransaction
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class ReceiptType(models.TextChoices):
    CUSTOMER = "CUSTOMER", "Customer Collection"
    ADVANCE = "ADVANCE", "Advance Collection"
    SECURITY_DEPOSIT = "SECURITY_DEPOSIT", "Security Deposit"
    REFUND = "REFUND", "Refund Receipt"
    # A supplier returning an unused advance or a credit we hold on them (vendor credits).
    SUPPLIER_REFUND = "SUPPLIER_REFUND", "Supplier Refund of Advance / Credit"
    # An employee handing back what they did not spend of a cash-purchase advance.
    # Credits the employee purchase account, so the running balance comes back down.
    EMPLOYEE_REFUND = "EMPLOYEE_REFUND", "Employee Returns Unspent Advance"


class ReceiptMethod(models.TextChoices):
    CHEQUE = "CHEQUE", "Cheque"
    EFT = "EFT", "Electronic Funds Transfer"
    CASH = "CASH", "Cash"
    RTGS = "RTGS", "RTGS"
    BEFTN = "BEFTN", "BEFTN"


class ReceiptStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    POSTED = "POSTED", "Posted"
    REVERSED = "REVERSED", "Reversed"
    REJECTED = "REJECTED", "Rejected"
    CANCELLED = "CANCELLED", "Cancelled"


class Receipt(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt_no = models.CharField(max_length=50, unique=True, blank=True)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='receipts')

    receipt_type = models.CharField(max_length=20, choices=ReceiptType.choices)

    # EMPLOYEE_REFUND: the employee handing the money back. Resolves to their party.
    payer_employee = models.ForeignKey(
        'snapshot.EmployeeModelSnapshot', null=True, blank=True, on_delete=models.PROTECT,
        related_name='receipts_returned',
        help_text='Employee returning unspent advance. Required for an EMPLOYEE_REFUND receipt.')
    payer_subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, null=True, blank=True, on_delete=models.PROTECT, related_name='receipts')
    payer_name = models.CharField(max_length=200, blank=True, default="")

    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='receipts')
    ar_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='receipt_ar_account',
        help_text='AR control / liability account to credit. Resolved from config when blank.')
    receipt_method = models.CharField(max_length=20, choices=ReceiptMethod.choices, default=ReceiptMethod.EFT)
    incoming_cheque = models.ForeignKey(
        'cheque_management.Cheque', null=True, blank=True, on_delete=models.PROTECT, related_name='receipts')

    amount = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='receipts')
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("1"))

    receipt_date = models.DateField(db_index=True)
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    narration = models.TextField(blank=True, default="")
    status = models.CharField(max_length=15, choices=ReceiptStatus.choices,
                              default=ReceiptStatus.DRAFT, db_index=True)

    bank_transaction = models.ForeignKey(
        BankTransaction, null=True, blank=True, on_delete=models.PROTECT, related_name='receipts')
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='receipts')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_receipts')
    submitted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='submitted_receipts')
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='approved_receipts')
    rejection_reason = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['payer_subsidiary_entity']),
            models.Index(fields=['receipt_no']),
        ]

    def __str__(self):
        return f"{self.receipt_no or '(draft)'} | {self.receipt_type} | {self.amount} | {self.status}"

    @property
    def allocated_total(self):
        return self.allocations.aggregate(s=models.Sum('allocated_amount'))['s'] or Decimal("0")

    @property
    def unapplied_amount(self):
        return (self.amount or Decimal("0")) - self.allocated_total

    def _generate_receipt_no(self):
        short = 'RCP'
        try:
            short = (self.company.company_short_name or self.company.company_name or 'RCP')[:6].upper()
        except Exception:
            pass
        from django.utils import timezone
        date_str = timezone.now().strftime('%y%m%d')
        prefix = f"{short}-RCP-{date_str}-"
        last = Receipt.objects.filter(receipt_no__startswith=prefix).order_by('-receipt_no').first()
        serial = int(last.receipt_no.rsplit('-', 1)[-1]) + 1 if last else 1
        return f"{prefix}{serial:05d}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.receipt_no:
            self.receipt_no = self._generate_receipt_no()
        super().save(*args, **kwargs)


class ReceiptAllocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    receipt = models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name='allocations')

    # Generic AR target (invoice / advance / deposit document)
    target_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True, on_delete=models.SET_NULL)
    target_object_id = models.CharField(max_length=255, blank=True, default="")
    reference = models.CharField(max_length=255, blank=True, default="")

    allocated_amount = models.DecimalField(max_digits=18, decimal_places=3,
                                           validators=[MinValueValidator(Decimal("0.001"))])

    class Meta:
        indexes = [models.Index(fields=['receipt'])]


class ReceiptStatusHistory(models.Model):
    receipt = models.ForeignKey(Receipt, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=15, choices=ReceiptStatus.choices)
    to_status = models.CharField(max_length=15, choices=ReceiptStatus.choices)
    action_note = models.TextField(blank=True, default="")
    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-acted_at']
        indexes = [models.Index(fields=['receipt', 'acted_at'])]
