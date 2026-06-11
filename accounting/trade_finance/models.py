import uuid
from decimal import Decimal

from django.db import models

from accounting.models import Account, Currency, JournalEntry
from accounting.bank_management.models import BankAccount
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


# ── Letter of Credit ─────────────────────────────────────────────────────────
class LCType(models.TextChoices):
    SIGHT = "SIGHT", "Sight LC"
    USANCE = "USANCE", "Usance LC"


class LCStatus(models.TextChoices):
    APPLICATION = "APPLICATION", "Application"
    APPROVED = "APPROVED", "Approved"
    ISSUED = "ISSUED", "Issued"
    AMENDED = "AMENDED", "Amended"
    SHIPPED = "SHIPPED", "Shipped"
    SETTLED = "SETTLED", "Settled"
    CLOSED = "CLOSED", "Closed"
    CANCELLED = "CANCELLED", "Cancelled"
    EXPIRED = "EXPIRED", "Expired"


class LetterOfCredit(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='letters_of_credit')
    lc_no = models.CharField(max_length=60, unique=True, blank=True)
    beneficiary_name = models.CharField(max_length=200)
    lc_type = models.CharField(max_length=10, choices=LCType.choices, default=LCType.SIGHT)

    issuing_bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='letters_of_credit')
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='letters_of_credit')
    margin_pct = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal("0"))
    margin_amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    commission = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    charges = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))

    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=LCStatus.choices, default=LCStatus.APPLICATION)

    margin_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='lc_margin')
    commission_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='lc_commission')
    settlement_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='lc_settlement',
        help_text='AP / Inventory account debited on settlement.')
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    margin_journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='lc_margins')
    settlement_journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='lc_settlements')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['expiry_date'])]

    def __str__(self):
        return f"{self.lc_no} | {self.amount} | {self.status}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.lc_no:
            from django.utils import timezone
            self.lc_no = f"LC-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)


class LCAmendment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lc = models.ForeignKey(LetterOfCredit, on_delete=models.CASCADE, related_name='amendments')
    amendment_date = models.DateField()
    new_amount = models.DecimalField(max_digits=18, decimal_places=3, null=True, blank=True)
    new_expiry_date = models.DateField(null=True, blank=True)
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)


class LCShipment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    lc = models.ForeignKey(LetterOfCredit, on_delete=models.CASCADE, related_name='shipments')
    shipment_date = models.DateField()
    document_ref = models.CharField(max_length=120, blank=True, default="")
    note = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)


# ── Bank Guarantee ───────────────────────────────────────────────────────────
class BGType(models.TextChoices):
    BID_BOND = "BID_BOND", "Bid Bond"
    PERFORMANCE = "PERFORMANCE", "Performance Guarantee"
    RETENTION = "RETENTION", "Retention Guarantee"
    ADVANCE = "ADVANCE", "Advance Payment Guarantee"


class BGStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ISSUED = "ISSUED", "Issued"
    AMENDED = "AMENDED", "Amended"
    CLAIMED = "CLAIMED", "Claimed"
    RELEASED = "RELEASED", "Released"
    EXPIRED = "EXPIRED", "Expired"


class BankGuarantee(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='bank_guarantees')
    bg_no = models.CharField(max_length=60, unique=True, blank=True)
    bg_type = models.CharField(max_length=12, choices=BGType.choices)
    beneficiary_name = models.CharField(max_length=200)

    issuing_bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='bank_guarantees')
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='bank_guarantees')
    margin_amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    commission = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))

    issue_date = models.DateField(null=True, blank=True)
    expiry_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=BGStatus.choices, default=BGStatus.DRAFT)

    margin_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='bg_margin')
    commission_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='bg_commission')
    claim_expense_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name='bg_claim')
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    margin_journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='bg_margins')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['expiry_date'])]

    def __str__(self):
        return f"{self.bg_no} | {self.bg_type} | {self.amount} | {self.status}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.bg_no:
            from django.utils import timezone
            self.bg_no = f"BG-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)


class BGClaim(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    guarantee = models.ForeignKey(BankGuarantee, on_delete=models.CASCADE, related_name='claims')
    claim_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    note = models.TextField(blank=True, default="")
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
