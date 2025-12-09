import uuid

from django.core.exceptions import ValidationError
from django.db import models
from .utils import generate_boq_header_code
from project_management.models import Project, ProjectWorks
from inventory_management.models import Item

class BOQHeader(models.Model):
    """
    Bill of Quantities Header Model
    """
    
    BOQHeader_STATUS_CHOICES = (
        ('draft', 'Draft'),
        ('pending', 'Pending'),
        ('approved', 'Approved')
    )
    
    code = models.CharField(max_length=50, unique=True, null=False, blank=False)
    
    project = models.ForeignKey(
        Project, 
        null=False, 
        blank=False, 
        on_delete=models.PROTECT,
        related_name='boq_headers'
    )
    project_work = models.ForeignKey(
        ProjectWorks, 
        null=False, 
        blank=False, 
        on_delete=models.PROTECT,
        related_name='boq_headers'
    )
    
    title = models.CharField(null=False, blank=False, max_length=100)
    version = models.IntegerField(null=False, blank=False, default=1)
    
    created_at = models.DateTimeField(null=False, blank=False, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    status = models.CharField(
        choices=BOQHeader_STATUS_CHOICES, 
        max_length=15,
        default='draft'
    )
    
    class Meta:
        verbose_name = 'BOQ Header'
        verbose_name_plural = 'BOQ Headers'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['code']),
            models.Index(fields=['project', 'project_work']),
            models.Index(fields=['status']),
            models.Index(fields=['created_at']),
        ]
        # Ensure unique combination of project, work, and version
        unique_together = [['project', 'project_work', 'version']]
    
    def clean(self):
        """Validate BOQ Header data"""
        # Validate that project_work belongs to the project
        if self.project_work and self.project:
            if self.project_work.project != self.project:
                raise ValidationError({
                    'project_work': 'Project work must belong to the selected project.'
                })
        
        # Validate version is positive
        if self.version and self.version < 1:
            raise ValidationError({
                'version': 'Version must be a positive integer.'
            })
    
    def save(self, *args, **kwargs):
        """Auto-generate code if not provided"""
        if not self.code:
            self.code = generate_boq_header_code(self)
        
        self.full_clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"BOQ Header | {self.code} | {self.title} | Version: {self.version} | Status: {self.get_status_display()}"
    