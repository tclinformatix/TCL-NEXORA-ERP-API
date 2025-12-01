from django.db import models
from snapshot.models import *
# Create your models here.

class ProjectType(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.DO_NOTHING)
    type_name=models.CharField(max_length=100,null=False,blank=False)
    
    class Meta:
        verbose_name="Project Type"
        verbose_name_plural='Project Types'
        
    def __str__(self):
        return f"Project Type: {self.type_name} | Company: {self.company.company_name} | ID: {self.id}"

class Project(models.Model):
    project_code=models.CharField(
        primary_key=True,max_length=20,null=False,blank=False,default='',unique=True
    )
    project_type=models.ForeignKey(ProjectType,on_delete=models.DO_NOTHING,null=False,blank=False)
    project_location=models.ForeignKey(LocationModelSnapshot,on_delete=models.SET_NULL,null=True,blank=True)
    
    project_name=models.CharField(null=False,blank=False,max_length=100)
    manager=models.ForeignKey(
        EmployeeModelSnapshot,on_delete=models.SET_NULL,null=True
    )
    short_name=models.CharField(null=True,blank=True,max_length=50)
    
    project_value=models.DecimalField(null=False,blank=False,max_digits=20,decimal_places=4)
    
    class Meta:
        verbose_name='Project'
        verbose_name_plural='Projects'
    
    def __str__(self):
        return f"Project | Name: {self.project_name} | Short name: {self.short_name} | Location: {self.project_location.location_name} | Company: {self.project_type.company.company_name}"


class ProjectWorks(models.Model):
    '''Works under the projects'''
    
    PROJECT_WORK_STATUS_CHOICES=(
        ('pending','Pending'),
        ('planned','Planned'),
        ('in_progress','In Progress'),
        ('paused','Paused'),
        ('delayed','Delayed'),
        ('cancelled','Cancelled'),
        ('completed','Completed'),
        ('closed','Closed')
    )
    
    project_work_id=models.CharField(primary_key=True,unique=True,max_length=20,null=False,blank=False)
    project=models.ForeignKey(Project,on_delete=models.CASCADE,null=False,blank=False)
    parent_work=models.ForeignKey('ProjectWorks',on_delete=models.CASCADE,null=True,blank=True)
    
    project_work_name=models.CharField(null=False,blank=False,max_length=100)
    project_work_status=models.CharField(choices=PROJECT_WORK_STATUS_CHOICES,null=False,blank=False,max_length=20,default='pending')
    
    created_at=models.DateField(null=False,blank=False,auto_now_add=True)
    expected_delivery_date=models.DateField(null=True,blank=True)
    
    class Meta:
        verbose_name="Project Work"
        verbose_name_plural="Project Works"
    
    def __str__(self):
        return f"Project Work | Work ID: {self.project_work_id} | Name: {self.project_work_name} | Project: {self.project.project_name} | Status: {self.project_work_status}"
    