from django.db import models
from django.core.exceptions import ValidationError
from snapshot.models import *
import uuid
from system_manager.utils.model_utils import ModelSettings

class ProjectType(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)
    company = models.ForeignKey(CompanyModelSnapShot, null=False, blank=False, on_delete=models.DO_NOTHING)
    type_name = models.CharField(max_length=100, null=False, blank=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Project Type"
        verbose_name_plural = 'Project Types'
        
    def __str__(self):
        return f"Project Type: {self.type_name} | Company: {self.company.company_name} | ID: {self.id}"


class Project(models.Model):
    project_code = models.CharField(
        primary_key=True, max_length=100, null=False, blank=False, default='', unique=True
    )
    project_type = models.ForeignKey(ProjectType, on_delete=models.DO_NOTHING, null=True, blank=True)
    project_location = models.ForeignKey(LocationModelSnapshot, on_delete=models.SET_NULL, null=True, blank=True)
    
    project_name = models.CharField(null=False, blank=False, max_length=100)
    manager = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.SET_NULL, null=True, blank=True
    )
    short_name = models.CharField(null=True, blank=True, max_length=50)
    
    project_value = models.DecimalField(null=True, blank=True, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES)
    
    created_at = models.DateTimeField(auto_now_add=True,null=True,blank=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)
    
    class Meta:
        verbose_name = 'Project'
        verbose_name_plural = 'Projects'
        ordering = ['-created_at']
    
    def clean(self):
        """Validate project data"""
        if self.project_value and self.project_value <= 0:
            raise ValidationError({'project_value': 'Project value must be greater than 0.'})
    
    def save(self, *args, **kwargs):
        # Auto-generate project_code if empty
        if not self.project_code:
            self.project_code = self.generate_project_code()
        self.full_clean()
        super().save(*args, **kwargs)
    
    def generate_project_code(self):
        """Generate project code: {short_name or project_name[:3]}-{project_type.id[:3]}-{location.reference_id}"""
        from .utils import generate_project_code
        return generate_project_code(self)
    
    def __str__(self):
        location_name = self.project_location.location_name if self.project_location else 'No Location'
        return f"Project | {self.project_name} | Code: {self.project_code} | Location: {location_name}"


class ProjectWorks(models.Model):
    '''Works under the projects'''
    
    PROJECT_WORK_STATUS_CHOICES = (
        ('pending', 'Pending'),
        ('planned', 'Planned'),
        ('in_progress', 'In Progress'),
        ('paused', 'Paused'),
        ('delayed', 'Delayed'),
        ('cancelled', 'Cancelled'),
        ('completed', 'Completed'),
        ('closed', 'Closed')
    )
    
    project_work_id = models.CharField(primary_key=True, unique=True, max_length=30, null=False, blank=False)
    project = models.ForeignKey(Project, on_delete=models.CASCADE, null=False, blank=False, related_name='works')
    parent_work = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='sub_works')
    
    project_work_name = models.CharField(null=False, blank=False, max_length=100)
    project_work_status = models.CharField(
        choices=PROJECT_WORK_STATUS_CHOICES, 
        null=False, 
        blank=False, 
        max_length=20, 
        default='pending'
    )
    
    created_at = models.DateField(null=True, blank=True, auto_now_add=True)
    expected_delivery_date = models.DateField(null=True, blank=True)
    
    class Meta:
        verbose_name = "Project Work"
        verbose_name_plural = "Project Works"
        ordering = ['created_at']
    
    def clean(self):
        """Validate project work data"""
        if self.expected_delivery_date and self.created_at:
            if self.expected_delivery_date < self.created_at:
                raise ValidationError({
                    'expected_delivery_date': 'Expected delivery date cannot be before creation date.'
                })
        
        # Prevent circular parent relationships
        if self.parent_work:
            if self.parent_work == self:
                raise ValidationError({'parent_work': 'A work cannot be its own parent.'})
            
            if self.parent_work.project != self.project:
                raise ValidationError({
                    'parent_work': 'Parent work must belong to the same project.'
                })
    
    def save(self, *args, **kwargs):
        # Auto-generate project_work_id if empty
        if not self.project_work_id:
            self.project_work_id = self.generate_work_id()
        self.full_clean()
        super().save(*args, **kwargs)
    
    def generate_work_id(self):
        """Generate work ID: {work_name[:3]}-{project_code}-{counter:03d}"""
        from .utils import generate_project_work_id
        return generate_project_work_id(self)
    
    def __str__(self):
        return f"Work | {self.project_work_name} | ID: {self.project_work_id} | Status: {self.project_work_status}"
    

class WorkType(models.Model):
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    work_type=models.CharField(null=False,blank=False,unique=True)
    
    class Meta:
        verbose_name="Work Type"
        verbose_name_plural="Work Types"
    
    def __str__(self):
        return f"Work Type: {self.work_type} | Company: {self.company.company_name}"
    
class WorkBreakdown(models.Model):
    work_type=models.ForeignKey(WorkType,null=False,blank=False,on_delete=models.PROTECT)
    name=models.CharField(null=False,blank=False,max_length=100,unique=True)
    code=models.CharField(null=False,blank=True,unique=True,default='')

    class Meta:
        verbose_name="Work Breakdown"

    def save(self, *args, **kwargs):
        if not self.code:
            self.code = self.generate_code()
        super().save(*args, **kwargs)

    def generate_code(self):
        from .utils import generate_work_breakdown_code
        return generate_work_breakdown_code(self)

    def __str__(self):
        return f"Work Breakdown: {self.name} | Code: {self.code} | Work Type: {self.work_type.work_type}"
    