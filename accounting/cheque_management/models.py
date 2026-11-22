import uuid
from authentication.models import ERPUserModel
from cost_center.models import CostCenter
from project_management.models import Project
from accounting.models import Account, Journal, JournalEntry
from accounting.bank_management.models import BankAccount, Bank
from accounting.subsidiary_ledger_management.models import SubsidiaryEntity,AccountSubLedgerPolicy,SubLedgerStrictness
from snapshot.models import CompanyModelSnapShot
from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from decimal import Decimal


class ChequeDirection(models.TextChoices):
    ISSUED = "ISSUED", "Issued"
    RECEIVED = "RECEIVED", "Received"


class ChequeStatus(models.TextChoices):
    # Common
    DRAFT = "DRAFT", "Draft"
    CANCELLED = "CANCELLED", "Cancelled"

    # Issued flow
    ISSUED = "ISSUED", "Issued"
    PRESENTED = "PRESENTED", "Presented"
    CLEARED = "CLEARED", "Cleared"
    BOUNCED = "BOUNCED", "Bounced"
    STOPPED = "STOPPED", "Stopped"

    # Received flow (use RECEIVED + DEPOSITED)
    RECEIVED = "RECEIVED", "Received"
    DEPOSITED = "DEPOSITED", "Deposited"


class BounceReason(models.TextChoices):
    INSUFFICIENT_FUNDS = "INSUFFICIENT_FUNDS", "Insufficient funds"
    SIGNATURE_MISMATCH = "SIGNATURE_MISMATCH", "Signature mismatch"
    STALE_CHEQUE = "STALE_CHEQUE", "Stale cheque"
    STOP_PAYMENT = "STOP_PAYMENT", "Stop payment"
    OTHER = "OTHER", "Other"


class ChequeBookStatus(models.TextChoices):
    ACTIVE = "ACTIVE", "Active"
    CLOSED = "CLOSED", "Closed"
    

class ChequeBook(models.Model):
    id=models.UUIDField(null=False,blank=False,default=uuid.uuid4,primary_key=True)
    
    bank_account=models.ForeignKey(BankAccount,null=False,blank=False,on_delete=models.PROTECT)
    cheque_book_no=models.CharField(null=False,blank=False,max_length=200)
    cheque_book_name=models.TextField(null=True,blank=True)
    prefix = models.CharField(max_length=20, blank=True, default="")

    # book page
    first_page_number=models.IntegerField(null=False,blank=False)
    last_page_number=models.IntegerField(null=False,blank=False)
    total_pages=models.IntegerField(null=False,blank=False)
    
    description=models.TextField(null=True,blank=True)
    status = models.CharField(max_length=20, choices=ChequeBookStatus.choices, default=ChequeBookStatus.ACTIVE)
    
    created_at=models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name="Cheque Book"
        verbose_name_plural="Cheque Books"
        unique_together = ("bank_account", "cheque_book_no")
        ordering=['-created_at']
    
    def __str__(self):
        return f"Cheque Book No: {self.cheque_book_no} ({self.first_page_number} - {self.last_page_number}) ({self.total_pages}) - Bank Account: {self.bank_account}"
    
    def calculate_total_pages(self):
        return (self.last_page_number-self.first_page_number)+1
    
    def increase_used_page_upon_cheque_generate(self):
        pass
    
    def save(self,*args, **kwargs):
        self.total_pages=self.calculate_total_pages()
        return super().save(*args, **kwargs)
    
class ChequeLeafStatus(models.TextChoices):
    AVAILABLE = "AVAILABLE", "Available"
    USED = "USED", "Used"
    VOID = "VOID", "Void"
    
class ChequeLeaf(models.Model):
    
    cheque_book = models.ForeignKey(ChequeBook, on_delete=models.PROTECT, related_name="leaves")
    cheque_page_number=models.CharField(max_length=50, db_index=True)
    numeric_number = models.PositiveIntegerField(db_index=True)

    status = models.CharField(max_length=20, choices=ChequeLeafStatus.choices, default=ChequeLeafStatus.AVAILABLE)

    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("cheque_book", "cheque_page_number")
        indexes = [
            models.Index(fields=["cheque_book", "numeric_number"]),
            models.Index(fields=["status"]),
        ]

    def __str__(self):
        return f"Cheque Leaf: {self.cheque_page_number}({self.numeric_number}) - {self.cheque_book}"
    

class Cheque(models.Model):

    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    direction = models.CharField(max_length=20, choices=ChequeDirection.choices)
        
    project=models.ForeignKey(Project,on_delete=models.PROTECT)
    cost_center=models.ForeignKey(CostCenter,on_delete=models.PROTECT)
    account=models.ForeignKey(Account,on_delete=models.PROTECT)
    subsidiary_entity=models.ForeignKey(SubsidiaryEntity,null=True,blank=True,on_delete=models.PROTECT)
    
    journal_type=models.ForeignKey(Journal,on_delete=models.PROTECT)
    bank_account=models.ForeignKey(BankAccount,on_delete=models.PROTECT)
    cheque_book = models.ForeignKey(ChequeBook, null=True, blank=True, on_delete=models.PROTECT)
    cheque_leaf = models.OneToOneField(ChequeLeaf, null=True, blank=True, on_delete=models.PROTECT)
    
    cheque_number = models.CharField(max_length=50, db_index=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])

    cheque_date = models.DateField(db_index=True)      # date written on cheque
    received_or_issued_date = models.DateField(db_index=True)  # date you received or handed over

    clearing_date=models.DateField(null=False,blank=False) # Date the cheque is honored by the bank
    payee_name = models.CharField(max_length=200, blank=True, default="")  # for issued
    drawer_name = models.CharField(max_length=200, blank=True, default="") # for received
    
    status = models.CharField(max_length=20, choices=ChequeStatus.choices, db_index=True)
    
    is_post_dated = models.BooleanField(default=False)

    # operational dates
    presented_date = models.DateField(null=True, blank=True)
    deposited_date = models.DateField(null=True, blank=True)
    cleared_date = models.DateField(null=True, blank=True)
    bounced_date = models.DateField(null=True, blank=True)
    
    bounce_reason = models.CharField(max_length=30, choices=BounceReason.choices, blank=True, default="")
    bounce_note = models.TextField(blank=True, default="")
        
    bank_reference = models.CharField(max_length=120, blank=True, default="")  # statement ref/txn id
    remarks = models.TextField(blank=True, default="")
    
    # Accounting posting references (to prevent duplicates)
    # Stage-1 entry: outgoing issue (Dr AP / Cr outstanding-clearing) or incoming receipt
    # (Dr cheques-in-hand / Cr AR). Stage-2 entry: clearing (moves clearing <-> Bank).
    posted_journal_id = models.ForeignKey(JournalEntry,null=True, blank=True, db_index=True,on_delete=models.PROTECT)   # stage-1 (issue/receipt) entry
    clearing_journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name='cheque_clearing_entries')   # stage-2 (clear) entry
    bounce_fee_txn = models.ForeignKey(
        'bank_management.BankTransaction', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='cheque_bounce_fees')
    posted_at = models.DateTimeField(null=True, blank=True)
    
    print_count=models.IntegerField(null=False,blank=False,default=0)
    
    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        indexes = [
            models.Index(fields=["company", "direction", "status"]),
            models.Index(fields=["company", "subsidiary_entity"]),
            models.Index(fields=["company", "cheque_number"]),
        ]
    
    def __str__(self):
        return f"Cheque Entry: {self.pk} - Project: {self.project.project_name} | Company: {self.bank_account.bank.company.company_name}"
    
    def validate_subsidiary_tagging(self):
        try:
            if self.account:
                policy=AccountSubLedgerPolicy.objects.filter(
                    company=self.bank_account.bank.company,
                    account=self.account,
                    is_active=True
                ).first()
                if not policy:
                    return
                if policy.strictness==SubLedgerStrictness.REQUIRED:
                    if not self.subsidiary_entity:
                        raise ValidationError("This account requires a subsidiary entity (subledger tag).")

            else:
                raise ValidationError("Account head must be selected.")
        except Exception as e:
            raise ValidationError
    
    def save(self,*args, **kwargs):
        self.validate_subsidiary_tagging()
        super().save(*args, **kwargs)

class ChequeCostAllocation(models.Model):
    """How one cheque's amount splits over cost centres.

    A consolidated payroll cheque pays employees from several locations at once, so no single
    cost centre is true of it. The voucher behind it already books each employee's cost centre
    on both legs; these rows say the same of the cheque itself, so the cheque register can be
    read by cost centre and a bounce fee is charged back in the same proportions. A cheque with
    no allocations is wholly its own ``cost_center``.
    """
    cheque = models.ForeignKey(Cheque, on_delete=models.CASCADE, related_name='cost_allocations')
    cost_center = models.ForeignKey(CostCenter, on_delete=models.PROTECT)
    project = models.ForeignKey(Project, null=True, blank=True, on_delete=models.PROTECT)
    amount = models.DecimalField(max_digits=18, decimal_places=2,
                                 validators=[MinValueValidator(Decimal("0.01"))])
    headcount = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['cheque', 'cost_center'],
                                    name='uniq_cheque_cost_allocation'),
        ]

    def __str__(self):
        return f"{self.cheque_id}: {self.cost_center_id} {self.amount}"


class ChequeStatusHistory(models.Model):
    cheque = models.ForeignKey(Cheque, on_delete=models.CASCADE, related_name="history")
    from_status = models.CharField(max_length=20, choices=ChequeStatus.choices)
    to_status = models.CharField(max_length=20, choices=ChequeStatus.choices)

    action_note = models.TextField(blank=True, default="")

    acted_at = models.DateTimeField(auto_now_add=True)
    acted_by = models.ForeignKey(ERPUserModel, null=True, blank=True, on_delete=models.PROTECT)
    acted_by_name = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        indexes = [models.Index(fields=["cheque", "acted_at"])]

class DepositSlip(models.Model):
    company = models.ForeignKey(CompanyModelSnapShot,db_index=True,on_delete=models.PROTECT)
    bank_account_id = models.ForeignKey(BankAccount,db_index=True,on_delete=models.PROTECT)

    slip_number = models.CharField(max_length=50, db_index=True)
    deposit_date = models.DateField(db_index=True)

    remarks = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    # Optional accounting posting references if you post at deposit stage
    posted_journal_id = models.ForeignKey(JournalEntry,null=True, blank=True, db_index=True,on_delete=models.PROTECT)

    class Meta:
        unique_together = ("company", "slip_number")
        indexes = [models.Index(fields=["company_id", "bank_account_id", "deposit_date"])]

    def __str__(self):
        return f"Deposit Slip: {self.slip_number}"


class DepositSlipItem(models.Model):

    deposit_slip = models.ForeignKey(DepositSlip, on_delete=models.CASCADE, related_name="items")
    cheque = models.OneToOneField(Cheque, on_delete=models.PROTECT, related_name="deposit_item")

    class Meta:
        indexes = [models.Index(fields=["deposit_slip"])]

    def __str__(self):
        return f"Deposit Slip Item: {self.deposit_slip.slip_number} - Cheque: {self.cheque}"


# =============================================================================
# Cheque printing (industry-standard overlay onto pre-printed cheque stock)
# =============================================================================

# Default field layout in millimetres, measured from the TOP-LEFT of the cheque.
# Tuned for a Bangladeshi bank cheque (191 x 90.5 mm, e.g. Trust Bank Limited);
# users fine-tune per bank via the visual designer + calibration.
#
# The `date` field supports a per-digit "boxed" layout (DD MM YYYY in cells):
#   box_spacing  = mm step (pitch) between each digit cell (0 = print as one plain string)
#   group_gap    = extra mm added after the DD and the MM groups
#   box_*        = cell geometry (start_x/width/gap/height) used only by the on-screen
#                  designer guide; the PDF renderer ignores these keys.
# Coordinates below are measured from a real Trust Bank Limited cheque.
DEFAULT_CHEQUE_FIELDS = {
    "date":               {"x_mm": 137.0, "y_mm": 23.0, "font_size": 11, "align": "left",  "enabled": True,
                           "box_spacing": 6.3, "group_gap": 0.0,
                           "box_start_x": 135.8, "box_width": 5.5, "box_gap": 0.8, "box_height": 7.0},
    "payee_name":         {"x_mm": 32.0,  "y_mm": 36.0, "font_size": 11, "align": "left",  "enabled": True},
    "amount_words_line1": {"x_mm": 38.0,  "y_mm": 46.0, "font_size": 10, "align": "left",  "enabled": True},
    "amount_words_line2": {"x_mm": 16.0,  "y_mm": 54.0, "font_size": 10, "align": "left",  "enabled": True},
    "amount_figures":     {"x_mm": 133.0, "y_mm": 49.0, "font_size": 12, "align": "left",  "enabled": True},
    "ac_payee_crossing":  {"x_mm": 18.0,  "y_mm": 14.0, "font_size": 8,  "align": "left",  "enabled": True},
    "signatory":          {"x_mm": 150.0, "y_mm": 72.0, "font_size": 9,  "align": "left",  "enabled": False},
    "memo":               {"x_mm": 18.0,  "y_mm": 64.0, "font_size": 8,  "align": "left",  "enabled": False},
}


class ChequePrintTemplate(models.Model):
    """Per-bank coordinate template for overlay-printing variable fields onto
    pre-printed cheque stock. Coordinates are millimetres from the top-left; a
    global calibration offset nudges the whole layout to match a given printer."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(CompanyModelSnapShot, on_delete=models.DO_NOTHING, related_name='cheque_print_templates')
    bank = models.ForeignKey(Bank, null=True, blank=True, on_delete=models.PROTECT, related_name='cheque_print_templates')

    name = models.CharField(max_length=120)

    page_width_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("191.00"))
    page_height_mm = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("90.50"))

    # global printer alignment nudge (mm); +x = right, +y = down
    calibration_offset_x = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))
    calibration_offset_y = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("0.00"))

    fields = models.JSONField(default=dict, blank=True)
    crossing_text = models.CharField(max_length=60, blank=True, default="A/C PAYEE ONLY")

    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Cheque Print Template"
        verbose_name_plural = "Cheque Print Templates"
        ordering = ['-is_default', 'name']

    def __str__(self):
        return f"ChequePrintTemplate: {self.name} ({self.bank.name if self.bank else 'company-wide'})"

    def save(self, *args, **kwargs):
        if not self.fields:
            self.fields = dict(DEFAULT_CHEQUE_FIELDS)
        # Only one default per (company, bank) scope.
        if self.is_default:
            ChequePrintTemplate.objects.filter(
                company=self.company, bank=self.bank, is_default=True
            ).exclude(pk=self.pk).update(is_default=False)
        super().save(*args, **kwargs)


class ChequePrintLog(models.Model):
    """Audit row written on every (re)print; drives Cheque.print_count."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    cheque = models.ForeignKey(Cheque, on_delete=models.CASCADE, related_name='print_logs')
    template = models.ForeignKey(ChequePrintTemplate, null=True, blank=True, on_delete=models.SET_NULL, related_name='print_logs')

    printed_at = models.DateTimeField(auto_now_add=True)
    printed_by = models.ForeignKey(ERPUserModel, null=True, blank=True, on_delete=models.PROTECT)
    printed_by_name = models.CharField(max_length=255, blank=True, default="")

    is_reprint = models.BooleanField(default=False)
    reason = models.TextField(blank=True, default="")
    calibration_used = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Cheque Print Log"
        verbose_name_plural = "Cheque Print Logs"
        ordering = ['-printed_at']
        indexes = [models.Index(fields=["cheque", "printed_at"])]

    def __str__(self):
        return f"ChequePrintLog: cheque={self.cheque_id} reprint={self.is_reprint} at={self.printed_at}"

    