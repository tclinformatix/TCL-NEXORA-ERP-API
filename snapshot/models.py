import uuid
from django.db import models

# Create your models here.
DATA_SOURCE=(
        ('hrm',"HRM"),
)
HEALTH_CHOICES=(
        ('active','ACTIVE'),
        ('inactive','INACTIVE')
    )

class CompanyModelSnapShot(models.Model):    
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    reference_id=models.CharField(null=False,blank=False,max_length=10)
    reference_source=models.CharField(null=False,blank=False,default='hrm',choices=DATA_SOURCE)
    
    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)
    
    class Meta:
        verbose_name='Company Model Snapshot'
        verbose_name_plural='Company Model Snapshots'
    
    def __str__(self):
        return f"Company Model Snapshot ID: {self.id} -> {self.reference_source} ID: {self.reference_id} | {self.health}"
    
class LocationModelSnapshot(models.Model):
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    reference_id=models.CharField(null=False,blank=False,max_length=10)
    reference_source=models.CharField(null=False,blank=False,default='hrm',choices=DATA_SOURCE)
    
    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)
    
    class Meta:
        verbose_name='Location Model Snapshot'
        verbose_name_plural='Location Model Snapshots'
    
    def __str__(self):
        return f"Location Model Snapshot ID: {self.id} -> {self.reference_source} ID: {self.reference_id} | {self.health}"

class EmployeeModelSnapshot(models.Model):
    employee_id = models.CharField(
        max_length=20,
        null=False,
        blank=False,
        primary_key=True,
        verbose_name="Snapshot Employee ID"
    )
    employee_full_name=models.CharField(max_length=100,null=False,blank=False)
    employee_status = models.CharField(
        max_length=20,
        null=False,
        blank=False,
        verbose_name="Employment Status"
    )
    
    last_updated_at=models.DateTimeField(null=True,blank=True)
    
    health=models.CharField(null=False,default='active',choices=HEALTH_CHOICES)

    
    class Meta:
        verbose_name="Employee Model Snapshot"
        verbose_name_plural="Employee Model Snapshots"
    
    def __str__(self):
        return f"Employee Model Snapshot: Employee ID: {self.employee_id} -> {self.employee_full_name} | {self.employee_status}"
    