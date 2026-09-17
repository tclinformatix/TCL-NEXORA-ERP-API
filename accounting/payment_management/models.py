import uuid
from decimal import Decimal

from django.db import models
from django.core.validators import MinValueValidator

from accounting.models import Account, Currency, JournalEntry
from accounting.bank_management.models import BankAccount, BankTransaction
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class PaymentType(models.TextChoices):
    VENDOR = "VENDOR", "Vendor Payment"
    EMPLOYEE = "EMPLOYEE", "Employee Payment"
    TAX = "TAX", "Tax Payment"
    UTILITY = "UTILITY", "Utility Payment"
    PROJECT = "PROJECT", "Project Payment"
    MISC = "MISC", "Miscellaneous Payment"


class PaymentMethod(models.TextChoices):
    CHEQUE = "CHEQUE", "Cheque"
    EFT = "EFT", "Electronic Funds Transfer"
    CASH = "CASH", "Cash"
    RTGS = "RTGS", "RTGS"
    BEFTN = "BEFTN", "BEFTN"
    WIRE = "WIRE", "Wire Transfer"


class PaymentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    SUBMITTED = "SUBMITTED", "Submitted"
    APPROVED = "APPROVED", "Approved"
    RELEASED = "RELEASED", "Released"
    POSTED = "POSTED", "Posted"
    REVERSED = "REVERSED", "Reversed"
    REJECTED = "REJECTED", "Rejected"
    CANCELLED = "CANCELLED", "Cancelled"


class Payment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment_no = models.CharField(max_length=50, unique=True, blank=True)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='payments')

    payment_type = models.CharField(max_length=20, choices=PaymentType.choices)

    # Payee
    supplier = models.ForeignKey(
        'supplier_management.Vendor', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payments')
    payee_subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, null=True, blank=True, on_delete=models.PROTECT, related_name='payments')
    payee_name = models.CharField(max_length=200, blank=True, default="")

    # Bank + method
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='payments')
    ap_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='payment_ap_account',
        help_text='AP / expense / tax control account to debit. Resolved from config when blank.')
    payment_method = models.CharField(max_length=20, choices=PaymentMethod.choices, default=PaymentMethod.EFT)
    cheque = models.ForeignKey(
        'cheque_management.Cheque', null=True, blank=True, on_delete=models.PROTECT, related_name='payments')

    # Amounts
    amount = models.DecimalField(max_digits=18, decimal_places=3, validators=[MinValueValidator(Decimal("0.001"))])
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='payments')
    fx_rate = models.DecimalField(max_digits=18, decimal_places=6, default=Decimal("1"))
    withheld_ait = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    ait_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='payment_ait_account')

    payment_date = models.DateField(db_index=True)
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    narration = models.TextField(blank=True, default="")
    status = models.CharField(max_length=15, choices=PaymentStatus.choices,
                              default=PaymentStatus.DRAFT, db_index=True)

    # Posting + workflow
    bank_transaction = models.ForeignKey(
        BankTransaction, null=True, blank=True, on_delete=models.PROTECT, related_name='payments')
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='payments')

    created_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='created_payments')
    submitted_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='submitted_payments')
    approved_by = models.ForeignKey(
        EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT, related_name='approved_payments')
    rejection_reason = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(auto_now_add=True)
    posted_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['company', 'status']),
            models.Index(fields=['supplier']),
            models.Index(fields=['payment_no']),
        ]

    def __str__(self):
        return f"{self.payment_no or '(draft)'} | {self.payment_type} | {self.amount} | {self.status}"

    @property
    def allocated_total(self):
        return self.allocations.aggregate(s=models.Sum('allocated_amount'))['s'] or Decimal("0")

    def _generate_payment_no(self):
        short = 'PAY'
        try:
            short = (self.company.company_short_name or self.company.company_name or 'PAY')[:6].upper()
        except Exception:
            pass
        from django.utils import timezone
        date_str = timezone.now().strftime('%y%m%d')
        prefix = f"{short}-PAY-{date_str}-"
        last = Payment.objects.filter(payment_no__startswith=prefix).order_by('-payment_no').first()
        serial = int(last.payment_no.rsplit('-', 1)[-1]) + 1 if last else 1
        return f"{prefix}{serial:05d}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.payment_no:
            self.payment_no = self._generate_payment_no()
        super().save(*args, **kwargs)


class PaymentAllocation(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name='allocations')

    # Supplier settlement target: the posted vendor bill, which carries what is actually owed
    # (goods − discount ± adjustments + VAT − AIT withheld on the bill).
    vendor_bill = models.ForeignKey(
        'procurement.VendorBill', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payment_allocations')
    # Legacy target (allocations created before bills were paid directly): the GRN clearing
    # record, which holds goods + landed cost only. Read and settled, no longer created.
    purchase_payable = models.ForeignKey(
        'procurement.PurchasePayableRecord', null=True, blank=True, on_delete=models.PROTECT,
        related_name='payment_allocations')

    # Generic fallback target (expense/advance/tax docs)
    target_content_type = models.ForeignKey(
        'contenttypes.ContentType', null=True, blank=True, on_delete=models.SET_NULL)
    target_object_id = models.CharField(max_length=255, blank=True, default="")

    allocated_amount = models.DecimalField(max_digits=18, decimal_places=3,
                                           validators=[MinValueValidator(Decimal("0.001"))])

    class Meta:
        indexes = [models.Index(fields=['payment']), models.Index(fields=['purchase_payable']),
                   models.Index(fields=['vendor_bill'])]

    def __str__(self):
        return f"Alloc {self.allocated_amount} of {self.payment_id}"


class PaymentBatch(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    batch_no = models.CharField(max_length=50, unique=True, blank=True)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='payment_batches')
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='payment_batches')
    status = models.CharField(max_length=15, choices=PaymentStatus.choices, default=PaymentStatus.DRAFT)
    total_amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    def save(self, *args, **kwargs):
        if self._state.adding and not self.batch_no:
            from django.utils import timezone
            self.batch_no = f"PAYB-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.batch_no} | {self.status}"


class PaymentBatchItem(models.Model):
    batch = models.ForeignKey(PaymentBatch, on_delete=models.CASCADE, related_name='items')
    payment = models.OneToOneField(Payment, on_delete=models.PROTECT, related_name='batch_item')

    class Meta:
        indexes = [models.Index(fields=['batch'])]


class PaymentStatusHistory(models.Model):
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=15, choices=PaymentStatus.choices)
    to_status = models.CharField(max_length=15, choices=PaymentStatus.choices)
    action_note = models.TextField(blank=True, default="")
    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-acted_at']
        indexes = [models.Index(fields=['payment', 'acted_at'])]
