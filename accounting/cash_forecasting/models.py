import uuid
from decimal import Decimal

from django.db import models

from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class ForecastHorizon(models.TextChoices):
    DAILY = "DAILY", "Daily"
    WEEKLY = "WEEKLY", "Weekly"
    MONTHLY = "MONTHLY", "Monthly"
    QUARTERLY = "QUARTERLY", "Quarterly"
    ANNUAL = "ANNUAL", "Annual"


class ForecastSource(models.TextChoices):
    AR = "AR", "Accounts Receivable"
    AP = "AP", "Accounts Payable"
    PAYROLL = "PAYROLL", "Payroll"
    PROC = "PROC", "Procurement"
    PROJECT = "PROJECT", "Projects"
    LOAN = "LOAN", "Loan Schedule"
    TREASURY = "TREASURY", "Treasury Maturity"


class CashForecast(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='cash_forecasts')
    horizon = models.CharField(max_length=10, choices=ForecastHorizon.choices)
    as_of = models.DateField()
    opening_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    generated_at = models.DateTimeField(auto_now_add=True)
    generated_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-generated_at']
        indexes = [models.Index(fields=['company', 'as_of'])]


class CashForecastLine(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    forecast = models.ForeignKey(CashForecast, on_delete=models.CASCADE, related_name='lines')
    bucket_date = models.DateField()
    source = models.CharField(max_length=10, choices=ForecastSource.choices)
    inflow = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    outflow = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    confidence = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("1"))
    note = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ['bucket_date']
        indexes = [models.Index(fields=['forecast', 'bucket_date'])]
