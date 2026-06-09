import uuid
from decimal import Decimal

from django.db import models

from accounting.models import Account, Currency, FiscalPeriod, JournalEntry
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class RevaluationKind(models.TextChoices):
    UNREALIZED = "UNREALIZED", "Unrealized"
    REALIZED = "REALIZED", "Realized"


class RevaluationStatus(models.TextChoices):
    DRAFT = "DRAFT", "Draft"
    POSTED = "POSTED", "Posted"


class RevaluationRun(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='fx_runs')
    period = models.ForeignKey(FiscalPeriod, null=True, blank=True, on_delete=models.PROTECT)
    run_date = models.DateField()
    kind = models.CharField(max_length=12, choices=RevaluationKind.choices, default=RevaluationKind.UNREALIZED)
    status = models.CharField(max_length=10, choices=RevaluationStatus.choices, default=RevaluationStatus.DRAFT)
    total_gain_loss = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'run_date'])]


class RevaluationLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    run = models.ForeignKey(RevaluationRun, on_delete=models.CASCADE, related_name='lines')
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name='fx_reval_lines')
    currency = models.ForeignKey(Currency, on_delete=models.PROTECT)
    foreign_balance = models.DecimalField(max_digits=18, decimal_places=3)
    old_rate = models.DecimalField(max_digits=18, decimal_places=6)
    new_rate = models.DecimalField(max_digits=18, decimal_places=6)
    gain_loss = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['id']
