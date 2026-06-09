import uuid
from decimal import Decimal

from django.db import models

from accounting.bank_management.models import BankAccount
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class RestrictedCashTag(models.Model):
    """Marks part of a bank account's balance as restricted (escrow, lien, margin)."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='restricted_tags')
    reason = models.CharField(max_length=200)
    amount = models.DecimalField(max_digits=18, decimal_places=3)
    release_date = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['bank_account', 'is_active'])]

    def __str__(self):
        return f"Restricted {self.amount} on {self.bank_account_id} ({self.reason})"


class CashPositionSnapshot(models.Model):
    """Cached, non-authoritative snapshot of a derived cash position."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='cash_snapshots')
    bank_account = models.ForeignKey(BankAccount, null=True, blank=True, on_delete=models.PROTECT)
    as_of_date = models.DateField()
    gl_balance = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    restricted = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    outstanding_cheques = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    available = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-as_of_date']
        indexes = [models.Index(fields=['company', 'as_of_date'])]
