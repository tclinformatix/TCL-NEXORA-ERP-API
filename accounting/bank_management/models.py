import uuid
from django.db import models
from django.core.exceptions import ValidationError
from accounting.models import Account
from authentication.models import ERPUserModel
from snapshot.models import CompanyModelSnapShot,EmployeeModelSnapshot

class Bank(models.Model):
    id=models.UUIDField(null=False,blank=False,default=uuid.uuid4,primary_key=True)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    
    name=models.CharField(null=False,blank=False,max_length=200)
    short_name=models.CharField(null=False,blank=False,max_length=100)
    
    is_active=models.BooleanField(null=False,blank=False,default=True)
    
    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    created_by=models.ForeignKey(EmployeeModelSnapshot,null=False,blank=False,on_delete=models.PROTECT)
    
    class Meta:
        verbose_name='Bank'
        verbose_name_plural='Banks'
        ordering=['-created_at']
    
    def __str__(self):
        return f"Bank: {self.name} | Company: {self.company.company_name}"

class BankAccount(models.Model):
    
    ACCOUNT_TYPE_CHOICES=(
        ('current_account','Current Account'),
        ('checking_account','Checking Account'),
        ('savings_account','Savings Account'),
        ('salary_account','Salary Account'),
        ('fdr_account','FDR Account'),
        ('merchant_account','Merchant Account'),
        ('awca','Al-Wadeeah Current Account (AWCA)'),
        ('snd','Special/Short Notice Deposit Account (SND)')
        
    )
    
    id=models.UUIDField(null=False,blank=False,default=uuid.uuid4,primary_key=True)
    bank=models.ForeignKey(Bank,null=False,blank=False,on_delete=models.PROTECT)
    tagged_ledger_account=models.ForeignKey(Account,null=True,blank=True,on_delete=models.PROTECT)
    
    branch_name=models.CharField(null=False,blank=False,max_length=100)
    account_number=models.CharField(null=False,blank=False,max_length=35)
    account_type=models.CharField(choices=ACCOUNT_TYPE_CHOICES,null=False,blank=False,default='current_account')
    
    address=models.TextField(null=False,blank=False)
    city=models.CharField(null=False,blank=False,max_length=50)
    zip_code=models.CharField(null=False,blank=False,max_length=50)
    
    is_active=models.BooleanField(null=False,blank=False,default=True)
    
    created_at=models.DateTimeField(auto_now_add=True)
    created_by=models.ForeignKey(EmployeeModelSnapshot,null=False,blank=False,on_delete=models.PROTECT)

    
    class Meta:
        verbose_name='Bank Account'
        verbose_name_plural='Bank Accounts'
        ordering=['-created_at']
    
    def validate(self):
        if not self.tagged_ledger_account:
            raise ValidationError("Bank account must be tagged with an Account in Chart of Accounts.")
    
    def save(self, *args, **kwargs):
        self.validate()
        return super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.bank.name}: {self.get_account_type_display()} - {self.account_number} - Branch: {self.branch_name} | Company: {self.bank.company.company_name}"
            
            