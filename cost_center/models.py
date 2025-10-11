from django.db import models

from snapshot.models import *

# Create your models here.

class CostCenterType(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.DO_NOTHING)
    type_name=models.CharField(max_length=100,null=False,blank=False)
    
    class Meta:
        verbose_name='Cost Center Type / Project Type'
        verbose_name_plural='Cost Center Types / Project Types'

    
    def __str__(self):
        return f"Cost Center Type: Type: {self.type_name} Type Name: {self.type_name} ID: {self.id}"
    

class CostCenter(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4)
    cost_center_type=models.ForeignKey(CostCenterType,on_delete=models.SET_NULL,null=True,blank=True)
    cost_center_location=models.ForeignKey(LocationModelSnapshot,on_delete=models.SET_NULL,null=True,blank=True)
    
    cost_center_name=models.CharField(null=False,blank=False,max_length=100)
    manager=models.ForeignKey(EmployeeModelSnapshot,on_delete=models.SET_NULL,null=True)
    short_name=models.CharField(null=True,blank=True,max_length=50)
    
    project_value=models.DecimalField(null=True,blank=True,max_digits=20,decimal_places=4)
    
    class Meta:
        verbose_name='Cost Center / Project'
        verbose_name_plural='Cost Centers / Projects'
        
    def __str__(self):
        return f"Cost Center: Name:{self.cost_center_name} Type: {self.cost_center_type,''} Location {self.cost_center_location} Manager: {self.manager.employee_full_name if self.manager else ''} ID: {self.id}"