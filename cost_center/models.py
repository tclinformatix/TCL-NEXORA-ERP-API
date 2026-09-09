from django.db import models
from django.db.models import Q

from project_management.models import Project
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
        return f"Cost Center Type: Type Name: {self.type_name} ID: {self.id}"
    

class CostCenter(models.Model):
    CENTER_KIND_CHOICES = (
        ('cost', 'Cost Center'),
        ('profit', 'Profit Center'),
    )

    id=models.UUIDField(primary_key=True,default=uuid.uuid4)
    company=models.ForeignKey(CompanyModelSnapShot,null=True,blank=True,on_delete=models.DO_NOTHING,related_name='cost_centers')
    cost_center_type=models.ForeignKey(CostCenterType,on_delete=models.SET_NULL,null=True,blank=True)
    cost_center_location=models.ForeignKey(LocationModelSnapshot,on_delete=models.SET_NULL,null=True,blank=True)
    cost_center_project=models.ForeignKey(Project,null=True,blank=True,on_delete=models.PROTECT)

    cost_center_name=models.CharField(null=False,blank=False,max_length=100)
    # Finance dimension: a center is either a cost center or a profit center.
    center_kind=models.CharField(max_length=10,choices=CENTER_KIND_CHOICES,default='cost')
    manager=models.ForeignKey(EmployeeModelSnapshot,on_delete=models.SET_NULL,null=True)
    short_name=models.CharField(null=True,blank=True,max_length=50)

    is_active=models.BooleanField(default=True)

    # Which centre payroll charges to, for a location that carries more than one active
    # centre. Payroll's dimension is the employee's *location*, not a centre they pick, so
    # when a location has several active centres the choice needs to live on one of them
    # rather than on a separate mapping table - this is that flag. A location with exactly
    # one active centre needs no default; payroll resolves it directly.
    is_payroll_default = models.BooleanField(
        default=False,
        help_text=(
            'Of the active cost centres at this location, the one payroll charges salary '
            'to. Only meaningful when the location has more than one.'
        ),
    )

    class Meta:
        verbose_name='Cost Center'
        verbose_name_plural='Cost Centers'
        constraints = [
            models.UniqueConstraint(
                fields=['cost_center_location'],
                condition=Q(
                    is_active=True, is_payroll_default=True,
                    cost_center_location__isnull=False,
                ),
                name='uniq_payroll_default_cost_center_per_location',
            ),
        ]

    def __str__(self):
        return f"Cost Center: Name:{self.cost_center_name} Type: {self.cost_center_type,''} Location {self.cost_center_location} Manager: {self.manager.employee_full_name if self.manager else ''} ID: {self.id}"