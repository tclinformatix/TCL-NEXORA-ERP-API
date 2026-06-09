import uuid
from decimal import Decimal

from django.db import models

from accounting.models import Account, Currency, JournalEntry
from accounting.bank_management.models import BankAccount
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class RateType(models.TextChoices):
    FIXED = "FIXED", "Fixed"
    FLOATING = "FLOATING", "Floating"


class LoanStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    APPROVED = "APPROVED", "Approved"
    DISBURSED = "DISBURSED", "Disbursed"
    ACTIVE = "ACTIVE", "Active"
    CLOSED = "CLOSED", "Closed"
    DEFAULTED = "DEFAULTED", "Defaulted"


class LoanAccount(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='loans')
    reference_no = models.CharField(max_length=60, unique=True, blank=True)
    lender_subsidiary_entity = models.ForeignKey(
        SubsidiaryEntity, null=True, blank=True, on_delete=models.PROTECT, related_name='loans')
    lender_name = models.CharField(max_length=200, blank=True, default="")

    principal = models.DecimalField(max_digits=18, decimal_places=3)
    rate = models.DecimalField(max_digits=9, decimal_places=4, help_text="Annual interest rate %")
    rate_type = models.CharField(max_length=10, choices=RateType.choices, default=RateType.FIXED)
    disbursement_date = models.DateField()
    tenor_months = models.PositiveIntegerField()

    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='loans')
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT, related_name='loans')
    gl_loan_liability_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='loan_liability')
    gl_interest_expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='loan_interest_exp')
    cost_center = models.ForeignKey(CostCenter, null=True, blank=True, on_delete=models.PROTECT)

    outstanding_principal = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    accrued_interest = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    status = models.CharField(max_length=12, choices=LoanStatus.choices, default=LoanStatus.DRAFT)

    disbursement_journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name='loan_disbursements')

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status'])]

    def __str__(self):
        return f"{self.reference_no} | {self.principal} | {self.status}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.reference_no:
            from django.utils import timezone
            self.reference_no = f"LOAN-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)


class LoanRepaymentSchedule(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    loan = models.ForeignKey(LoanAccount, on_delete=models.CASCADE, related_name='schedule')
    seq = models.PositiveIntegerField()
    due_date = models.DateField()
    principal_due = models.DecimalField(max_digits=18, decimal_places=3)
    interest_due = models.DecimalField(max_digits=18, decimal_places=3)
    paid = models.BooleanField(default=False)
    paid_date = models.DateField(null=True, blank=True)
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['seq']
        unique_together = ('loan', 'seq')


class LoanInterestAccrual(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    loan = models.ForeignKey(LoanAccount, on_delete=models.CASCADE, related_name='accruals')
    accrual_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['accrual_date']
