import uuid
from decimal import Decimal

from django.db import models

from accounting.bank_management.models import BankAccount
from accounting.payment_management.models import Payment
from snapshot.models import CompanyModelSnapShot, EmployeeModelSnapshot


class EFTChannel(models.TextChoices):
    ACH = "ACH", "ACH"
    RTGS = "RTGS", "RTGS"
    BEFTN = "BEFTN", "BEFTN"
    SWIFT = "SWIFT", "SWIFT"
    WIRE = "WIRE", "Wire Transfer"


class EFTFileFormat(models.TextChoices):
    NACHA = "NACHA", "NACHA (ACH)"
    BEFTN_CSV = "BEFTN_CSV", "BEFTN CSV"
    MT103 = "MT103", "SWIFT MT103"


class EFTStatus(models.TextChoices):
    GENERATED = "GENERATED", "Generated"
    TRANSMITTED = "TRANSMITTED", "Transmitted"
    ACKED = "ACKED", "Acknowledged"
    SETTLED = "SETTLED", "Settled"
    REJECTED = "REJECTED", "Rejected"


class EFTInstruction(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.PROTECT, related_name='eft_instructions')
    bank_account = models.ForeignKey(BankAccount, on_delete=models.PROTECT, related_name='eft_instructions')

    file_ref = models.CharField(max_length=60, unique=True, blank=True)
    channel = models.CharField(max_length=10, choices=EFTChannel.choices)
    file_format = models.CharField(max_length=12, choices=EFTFileFormat.choices)
    status = models.CharField(max_length=12, choices=EFTStatus.choices, default=EFTStatus.GENERATED)

    generated_content = models.TextField(blank=True, default="")
    settlement_ref = models.CharField(max_length=120, blank=True, default="")
    rejection_reason = models.TextField(blank=True, default="")

    total_amount = models.DecimalField(max_digits=18, decimal_places=3, default=Decimal("0"))
    item_count = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.PROTECT)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['company', 'status']), models.Index(fields=['file_ref'])]

    def __str__(self):
        return f"{self.file_ref} | {self.channel} | {self.status}"

    def save(self, *args, **kwargs):
        if self._state.adding and not self.file_ref:
            from django.utils import timezone
            self.file_ref = f"EFT-{self.channel}-{timezone.now().strftime('%y%m%d%H%M%S')}"
        super().save(*args, **kwargs)


class EFTInstructionItem(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    instruction = models.ForeignKey(EFTInstruction, on_delete=models.CASCADE, related_name='items')
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name='eft_items')
    amount = models.DecimalField(max_digits=18, decimal_places=3)

    class Meta:
        indexes = [models.Index(fields=['instruction'])]
