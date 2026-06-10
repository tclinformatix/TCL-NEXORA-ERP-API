import uuid
from authentication.models import ERPUserModel
from cost_center.models import CostCenter
from project_management.models import Project
from accounting.models import Account, Journal, JournalEntry
from accounting.bank_management.models import BankAccount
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

    