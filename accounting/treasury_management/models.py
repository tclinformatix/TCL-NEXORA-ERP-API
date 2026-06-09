import uuid
from decimal import Decimal

from django.db import models

from accounting.models import Account, Currency, JournalEntry
from accounting.bank_management.models import BankAccount
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class InstrumentType(models.TextChoices):
    FD = "FD", "Fixed Deposit"
    TBILL = "TBILL", "Treasury Bill"
    BOND = "BOND", "Bond"
    MM = "MM", "Money Market"


class InstrumentStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    ACTIVE = "ACTIVE", "Active"
    MATURED = "MATURED", "Matured"
    LIQUIDATED = "LIQUIDATED", "Liquidated"


class TreasuryInstrument(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='treasury_instruments')
    reference_no = models.CharField(max_length=60, unique=True, blank=True)
    instrument_type = models.CharField(max_length=10, choices=InstrumentType.choices)

    principal = models.DecimalField(max_digits=18, decimal_places=3)
    rate = models.DecimalField(max_digits=9, decimal_places=4, help_text="Annual interest rate %")
    start_date = models.DateField()
    maturity_date = models.DateField()

    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='treasury_instruments')
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='treasury_instruments')
    gl_asset_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='treasury_asset')
    interest_income_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='treasury_interest')
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    accrued_interest = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    status = models.CharField(max_length=12, choices=InstrumentStatus.choices, default=InstrumentStatus.DRAFT)

    placement_journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_placements')
    maturity_journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='treasury_maturities')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['maturity_date'])]

    def __str__(self):
        return f"{self.reference_no} | {self.instrument_type} | {self.principal} | {self.status}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.reference_no:
            from django.utils import timezone
            self.reference_no = f"TI-{self.instrument_type}-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)


class TreasuryAccrual(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    instrument = models.ForeignKey(TreasuryInstrument, on_delete=models.CASCADE, related_name='accruals')
    accrual_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['accrual_date']
