import uuid
from project_management.models import Project
from accounting.models import Account, Journal
from accounting.bank_management.models import BankAccount
from django.db import models

class ChequeBook(models.Model):
    id=models.UUIDField(null=False,blank=False,default=uuid.uuid4,primary_key=True)
    
    bank_account=models.ForeignKey(BankAccount,null=False,blank=False,on_delete=models.PROTECT)
    cheque_book_no=models.CharField(null=False,blank=False,max_length=20)
    cheque_book_name=models.CharField(null=True,blank=True,max_length=50)
    
    # book page
    first_page_number=models.IntegerField(null=False,blank=False)
    last_page_number=models.IntegerField(null=False,blank=False)
    total_pages=models.IntegerField(null=False,blank=False)
    used_pages=models.IntegerField(null=False,blank=False,default=0)
    
    description=models.TextField(null=True,blank=True)
    is_active=models.BooleanField(null=False,blank=False,default=True)
    
    created_at=models.DateTimeField(auto_now_add=True)
    
    class Meta:
        verbose_name="Cheque Book"
        verbose_name_plural="Cheque Books"
        ordering=['-created_at']
    
    def __str__(self):
        return f"Cheque Book: {self.cheque_book_name} - Bank Account: {self.bank_account}"
    
    def calculate_total_pages(self):
        return (self.last_page_number-self.first_page_number)+1
    
    def increase_used_page_upon_cheque_generate(self):
        pass
    
    def save(self,*args, **kwargs):
        self.total_pages=self.calculate_total_pages()
        return super().save(*args, **kwargs)


# class ChequeRegister(models.Model):

#     id=models.UUIDField(null=False,blank=False,default=uuid.uuid4,primary_key=True)
    
#     project=models.ForeignKey(Project,on_delete=models.PROTECT)
#     account=models.ForeignKey(Account,on_delete=models.PROTECT)
#     journal_type=models.ForeignKey(Journal,on_delete=models.PROTECT)
#     bank_account=models.ForeignKey(BankAccount,on_delete=models.PROTECT)  
    
#     # issue



    