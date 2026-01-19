from uuid import uuid4
from authentication.models import ERPUserModel
from snapshot.models import CompanyModelSnapShot
from django.db import models

# Create your models here.

class Supplier(models.Model):
    
    id=models.UUIDField(null=False,blank=False,default=uuid4,primary_key=True)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    
    # Supplier Contact Information
    supplier_name=models.CharField(null=False,blank=False,unique=True,max_length=200)
    contact_no=models.CharField(null=True,blank=True,max_length=20)
    email=models.EmailField(null=True,blank=True)
    representative=models.CharField(null=True,blank=True,max_length=50)
    country=models.CharField(null=True,blank=True,max_length=50)
    office_address=models.TextField(null=False,blank=False)
    is_a_foreign_supplier=models.BooleanField(null=False,blank=False,default=False)
    
    # Supplier Bank account information
    bank_name=models.CharField(null=False,blank=False,max_length=200)
    branch_name=models.CharField(null=False,blank=False,max_length=200)
    account_name=models.CharField(null=False,blank=False,max_length=150)
    account_no=models.CharField(null=False,blank=False,max_length=100)
    bank_routing_no=models.CharField(null=False,blank=False,max_length=50)
    
    # business information
    tin_no=models.CharField(null=True,blank=True,max_length=100)
    bin_no=models.CharField(null=True,blank=True,max_length=100)
    
    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    created_by=models.ForeignKey(ERPUserModel,null=False,blank=False,on_delete=models.PROTECT)
    
    class Meta:
        verbose_name="Supplier Information"
        verbose_name_plural="Supplier Informations"
    
    def __str__(self):
        return f"Supplier: {self.supplier_name}"