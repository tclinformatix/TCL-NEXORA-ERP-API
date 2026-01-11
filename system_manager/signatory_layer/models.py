from django.db import models
from django.core.exceptions import ValidationError
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey
from snapshot.models import CompanyModelSnapShot, LocationModelSnapshot, EmployeeModelSnapshot


class ERPSignatoryEngine(models.Model):

    company = models.ForeignKey(
        CompanyModelSnapShot,
        on_delete=models.PROTECT,
        related_name='signatory_engines'
    )
    location = models.ForeignKey(
        LocationModelSnapshot,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name='signatory_engines'
    )
    
    # What type of model/task this engine handles
    task_content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        help_text='The model type this signatory engine applies to.'
    )
    
    name = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    
    # Configurable options
    allow_project_manager_first_signatory = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'ERP Signatory Engine'
        verbose_name_plural = 'ERP Signatory Engines'
        ordering = ['company', 'task_content_type']
        unique_together = ['company', 'location', 'task_content_type']

    def __str__(self):
        return f"{self.company} - {self.task_content_type.model} Signatory Engine"
    
    def get_layers_ordered(self):
        return self.layers.order_by('layer_number')
    
    def get_highest_layer_number(self):
        highest = self.layers.order_by('-layer_number').first()
        return highest.layer_number if highest else 0


# class ERPSignatoryLayer(models.Model):

#     engine = models.ForeignKey(
#         ERPSignatoryEngine,
#         on_delete=models.CASCADE,
#         related_name='layers'
#     )
#     layer_number = models.PositiveIntegerField(default=1)
#     name = models.CharField(max_length=255, blank=True, help_text='e.g., "Manager Approval", "Finance Review"')
#     signatories = models.ManyToManyField(
#         EmployeeModelSnapshot,
#         related_name='signatory_layers'
#     )
    
#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)

#     class Meta:
#         verbose_name = "ERP Signatory Layer"
#         verbose_name_plural = "ERP Signatory Layers"
#         ordering = ['engine', 'layer_number']
#         unique_together = ['engine', 'layer_number']

#     def __str__(self):
#         return f"{self.engine} - Layer {self.layer_number}"

#     def clean(self):
#         super().clean()
        
#         if self.layer_number < 1:
#             raise ValidationError("Layer number must be at least 1.")
        
#         # Validate sequential layers
#         if self.engine_id:
#             existing_layers = ERPSignatoryLayer.objects.filter(
#                 engine=self.engine
#             ).exclude(pk=self.pk).order_by('layer_number')
            
#             if existing_layers.exists():
#                 max_layer = existing_layers.last().layer_number
#                 if self.layer_number > max_layer + 1:
#                     raise ValidationError(
#                         f"Layer number must be sequential. Expected {max_layer + 1} or less, got {self.layer_number}."
#                     )

#     def save(self, *args, **kwargs):
#         self.full_clean()
#         super().save(*args, **kwargs)

#     def validate_signatories_unique(self, employees):
#         """Ensure employees aren't in other layers of the same engine."""
#         for employee in employees:
#             existing = ERPSignatoryLayer.objects.filter(
#                 engine=self.engine,
#                 signatories=employee
#             ).exclude(pk=self.pk)
            
#             if existing.exists():
#                 raise ValidationError(
#                     f"Employee {employee} is already assigned to layer {existing.first().layer_number}."
#                 )

#     def add_signatories(self, *employees):
#         self.validate_signatories_unique(employees)
#         self.signatories.add(*employees)

#     def set_signatories(self, employees):
#         self.validate_signatories_unique(employees)
#         self.signatories.set(employees)


# class ERPSignatoryApproval(models.Model):
#     APPROVAL_STATUS_CHOICES = [
#         ('Pending', 'Pending'),
#         ('Approved', 'Approved'),
#         ('Rejected', 'Rejected'),
#     ]

#     # Link directly to the task
#     task_content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
#     task_object_id = models.CharField(max_length=255)
#     task = GenericForeignKey('task_content_type', 'task_object_id')

#     # Link to which layer this approval is for
#     layer = models.ForeignKey(ERPSignatoryLayer, on_delete=models.PROTECT)
    
#     status = models.CharField(max_length=50, default='Pending', choices=APPROVAL_STATUS_CHOICES)
#     comments = models.TextField(blank=True)
#     action_by = models.ForeignKey(EmployeeModelSnapshot, null=True, blank=True, on_delete=models.SET_NULL)
#     action_at = models.DateTimeField(null=True, blank=True)
#     meta_data = models.JSONField(default=dict)

#     created_at = models.DateTimeField(auto_now_add=True)
#     updated_at = models.DateTimeField(auto_now=True)

#     class Meta:
#         unique_together = ['task_content_type', 'task_object_id', 'layer']
#         ordering = ['layer__layer_number']
        
#     @staticmethod
#     def get_current_layer_approval(task):
#         """Get the current pending approval for a task."""
#         content_type = ContentType.objects.get_for_model(task)
#         return ERPSignatoryApproval.objects.filter(
#             task_content_type=content_type,
#             task_object_id=str(task.pk),
#             status='Pending'
#         ).order_by('layer__layer_number').first()
    
#     def is_previous_layer_approved(self):
#         """Check if previous layer is approved (needed for sequential approval)."""
#         prev_layer_number = self.layer.layer_number - 1
        
#         if prev_layer_number < 1:
#             return True
        
#         prev_approval = ERPSignatoryApproval.objects.filter(
#             task_content_type=self.task_content_type,
#             task_object_id=self.task_object_id,
#             layer__layer_number=prev_layer_number
#         ).first()
        
#         return prev_approval and prev_approval.status == 'Approved'

#     def can_be_actioned_by(self, employee):
#         """Check if employee can approve/reject this."""
#         if self.status != 'Pending':
#             return False
#         if not self.is_previous_layer_approved():
#             return False
#         return self.layer.signatories.filter(pk=employee.pk).exists()

#     def approve(self, employee, comments=''):
#         from django.utils import timezone
        
#         if not self.can_be_actioned_by(employee):
#             raise ValidationError("Cannot approve this layer.")
        
#         self.status = 'Approved'
#         self.action_by = employee
#         self.action_at = timezone.now()
#         self.comments = comments
#         self.meta_data.setdefault(f'{timezone.now()}', {}).update({
#             'employee_id': employee.employee_id,
#             'employee_name': employee.employee_full_name,
#             'employee_company': employee.company_name,
#             'comment': comments,
#         })
#         self.save()

#     def reject(self, employee, comments=''):
#         from django.utils import timezone
        
#         if not self.can_be_actioned_by(employee):
#             raise ValidationError("Cannot reject this layer.")
        
#         self.status = 'Rejected'
#         self.action_by = employee
#         self.action_at = timezone.now()
#         self.comments = comments
#         self.meta_data.setdefault(f'{timezone.now().isoformat()}', {}).update({
#             'employee_id': employee.employee_id,
#             'employee_name': employee.employee_full_name,
#             'employee_company': employee.company_name,
#             'comment': comments,
#         })
#         self.save()

#     @staticmethod
#     def get_task_status(task):
#         """Derive overall status from approvals."""
#         content_type = ContentType.objects.get_for_model(task)
#         approvals = ERPSignatoryApproval.objects.filter(
#             task_content_type=content_type,
#             task_object_id=str(task.pk)
#         )
        
#         if approvals.filter(status='Rejected').exists():
#             return 'Rejected'
#         if approvals.filter(status='Pending').exists():
#             return 'In Progress'
#         if approvals.exists() and not approvals.exclude(status='Approved').exists():
#             return 'Approved'
#         return 'Unknown'

#     @staticmethod
#     def create_approvals_for_task(task, engine):
#         """Create all layer approvals for a task."""
#         content_type = ContentType.objects.get_for_model(task)
#         approvals = []
        
#         for layer in engine.layers.all():
#             approval = ERPSignatoryApproval.objects.create(
#                 task_content_type=content_type,
#                 task_object_id=str(task.pk),
#                 layer=layer,
#                 status='Pending'
#             )
#             approvals.append(approval)
        
#         return approvals