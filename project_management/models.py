from django.db import models, transaction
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
    
    project_name = models.TextField(null=False, blank=False)
    manager = models.ForeignKey(
        EmployeeModelSnapshot, on_delete=models.SET_NULL, null=True, blank=True
    )
    short_name = models.CharField(null=True, blank=True, max_length=50)
    
    project_value = models.DecimalField(null=True, blank=True, max_digits=ModelSettings.DECIMAL_MAX_DIGIT, decimal_places=ModelSettings.DECIMAL_PLACES)
    # The client the project is built for. Null for internal projects (own buildings, plant works).
    customer = models.ForeignKey(
        'customer_management.Customer', null=True, blank=True, on_delete=models.PROTECT, related_name='projects')
    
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
        # Auto-generate project_code if empty. The whole save runs inside one
        # transaction so the row lock generate_project_code() takes is held
        # until this INSERT actually lands — see project_management/utils.py.
        if not self.project_code:
            with transaction.atomic():
                self.project_code = self.generate_project_code()
                self.full_clean()
                super().save(*args, **kwargs)
            return
        self.full_clean()
        super().save(*args, **kwargs)
    
    def generate_project_code(self):
        """Generate project code: {short_name or project_name[:3]}-{project_type.id[:3]}-{location.reference_id}"""
        from .utils import generate_project_code
        return generate_project_code(self)
    
    def __str__(self):
        location_name = self.project_location.location_name if self.project_location else 'No Location'
        return f"Project | {self.project_name} | Code: {self.project_code} | Location: {location_name}"


class ProjectSignatoryLayer(models.Model):
    '''Per-project signatory chain, mirroring ERPSignatoryLayer but scoped to a Project
    instead of an ERPSignatoryEngine. Used when the engine has allow_project_signatory=True.'''

    project = models.ForeignKey(
        Project,
        on_delete=models.CASCADE,
        related_name='signatory_layers'
    )
    layer_number = models.PositiveIntegerField(default=1)
    name = models.CharField(max_length=255, blank=True, help_text='e.g., "Project Lead Approval"')
    signatories = models.ManyToManyField(
        EmployeeModelSnapshot,
        related_name='project_signatory_layers'
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Project Signatory Layer"
        verbose_name_plural = "Project Signatory Layers"
        ordering = ['project', 'layer_number']
        unique_together = ['project', 'layer_number']

    def __str__(self):
        return f"{self.project} - Layer {self.layer_number}"

    def clean(self):
        super().clean()

        if self.pk:
            original = ProjectSignatoryLayer.objects.get(pk=self.pk)

            if original.layer_number != self.layer_number:
                raise ValidationError(
                    "Layer number cannot be changed after creation."
                )

        if self.layer_number < 1:
            raise ValidationError("Layer number must be at least 1.")

        if not self.project_id:
            return

        existing_layers = (
            ProjectSignatoryLayer.objects
            .filter(project=self.project)
            .exclude(pk=self.pk)
            .order_by('layer_number')
        )

        if not existing_layers.exists():
            # First layer must be 1
            if self.layer_number != 1:
                raise ValidationError(
                    "The first layer of a project must have layer number 1."
                )
            return

        max_layer = existing_layers.last().layer_number

        # Only allow next immediate layer
        if self.layer_number != max_layer + 1:
            raise ValidationError(
                f"Layer number must be {max_layer + 1}. "
                f"Current highest layer is {max_layer}."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def validate_signatories_unique(self, employees):
        """Ensure employees aren't in other layers of the same project."""
        for employee in employees:
            existing = ProjectSignatoryLayer.objects.filter(
                project=self.project,
                signatories=employee
            ).exclude(pk=self.pk)

            if existing.exists():
                raise ValidationError(
                    f"Employee {employee} is already assigned to layer {existing.first().layer_number}."
                )

    def add_signatories(self, *employees):
        # self.validate_signatories_unique(employees)
        self.signatories.add(*employees)

    def set_signatories(self, employees):
        # self.validate_signatories_unique(employees)
        self.signatories.set(employees)

    @staticmethod
    def get_employee_layer(employee, project):
        """Get the layer in which an employee is assigned for a given project."""
        return ProjectSignatoryLayer.objects.filter(
            project=project,
            signatories__employee_id=employee.employee_id
        ).first()

    def delete(self, *args, **kwargs):
        highest_layer = (
            ProjectSignatoryLayer.objects
            .filter(project=self.project)
            .order_by('-layer_number')
            .first()
        )

        if highest_layer and highest_layer.pk != self.pk:
            raise ValidationError(
                f"Cannot delete Layer {self.layer_number}. "
                f"Delete Layer {highest_layer.layer_number} first."
            )

        super().delete(*args, **kwargs)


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
        # Auto-generate project_work_id if empty — see Project.save() for why
        # this holds one transaction across code generation and the INSERT.
        if not self.project_work_id:
            with transaction.atomic():
                self.project_work_id = self.generate_work_id()
                self.full_clean()
                super().save(*args, **kwargs)
            return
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
    project = models.ForeignKey(Project,null=True,blank=True,on_delete=models.PROTECT)
    # Uniqueness is scoped, not global — a work type name may repeat across
    # companies/projects. Was a global unique=True while the serializer only
    # checked per (company, project), so a second company using the same name
    # passed validation and then died on IntegrityError.
    work_type=models.CharField(null=False,blank=False)
            
    class Meta:
        verbose_name="Work Type"
        verbose_name_plural="Work Types"
        unique_together = [['company', 'project', 'work_type']]

    def __str__(self):
        return f"Work Type: {self.work_type} | Company: {self.company.company_name}"

class WorkBreakdown(models.Model):

    work_type=models.ForeignKey(WorkType,null=False,blank=False,on_delete=models.PROTECT)
    # Scoped to its work type, not global — see WorkType.work_type above for why.
    name=models.CharField(null=False,blank=False,max_length=100)
    code=models.CharField(null=False,blank=True,unique=True,default='')
    parent = models.ForeignKey('self',on_delete=models.SET_NULL,null=True,blank=True,help_text='Reference to Parent Work Breakdown')

    class Meta:
        verbose_name="Work Breakdown"
        unique_together = [['work_type', 'name']]

    def save(self, *args, **kwargs):
        # See Project.save() for why code generation and the INSERT share one
        # transaction.
        if not self.code:
            with transaction.atomic():
                self.code = self.generate_code()
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)

    def generate_code(self):
        from .utils import generate_work_breakdown_code
        return generate_work_breakdown_code(self)

    def __str__(self):
        return f"Work Breakdown: {self.name} | Code: {self.code} | Work Type: {self.work_type.work_type}"
    