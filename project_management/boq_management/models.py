import uuid
from django.core.exceptions import ValidationError
from django.db import models,transaction
from .utils import generate_boq_header_code
from project_management.models import Project, ProjectWorks,WorkBreakdown
from inventory_management.models import UnitOfMeasure
from django.utils.timezone import now
from system_manager.utils.model_utils import ModelSettings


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
    
    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)
    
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

class BOQHeaderLineItem(models.Model):
    boq_header=models.ForeignKey(BOQHeader,null=False,blank=False,on_delete=models.PROTECT,related_name='boq_header_lineitems')
    work_breakdown=models.ForeignKey(WorkBreakdown,null=True,blank=True,on_delete=models.PROTECT)
    reference_to_client_BOQ=models.CharField(null=True,blank=True,max_length=200) # MUST BE MANDATORY In frontend

    code = models.CharField(max_length=1000,unique=True,null=True,blank=True)
    description=models.TextField(null=False,blank=False)
    unit=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT)
    item_name = models.CharField(max_length=200,null=True,blank=True)
    
    quantity=models.DecimalField(null=False,blank=False,max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES)
    rate=models.DecimalField(null=False,blank=False,max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES)
    
    estimated_cost=models.DecimalField(null=False,blank=False,max_digits=ModelSettings.DECIMAL_MAX_DIGIT,decimal_places=ModelSettings.DECIMAL_PLACES)

    created_at = models.DateTimeField(null=True, blank=True, auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True,null=True,blank=True)
    
    class Meta:
        verbose_name="BOQ Header Line Item"
        verbose_name_plural="BOQ Header Line Items"
    
    def __str__(self):
        return f'''BOQ Header Line Item: BOQ Header Code:{self.boq_header.code if self.boq_header else ''} | Work Breakdown Code: {self.work_breakdown.code if self.work_breakdown else ''} | Work Quantity: {self.quantity} | Rate: {self.rate} | Estimated Cost {self.estimated_cost}'''

    def save(self, *args, **kwargs):
        if not self.code:
            with transaction.atomic():
                boq_header = self.boq_header
                project_short_name = boq_header.project.project_name.upper()
                prefix = "-".join(project_short_name.split("-")[:2])
                date_part = now().strftime("%m%y")
                last_item = BOQHeaderLineItem.objects.select_for_update().filter(
                    boq_header=boq_header
                ).order_by("-code").first()

                if last_item and last_item.code:
                    try:
                        last_seq = int(last_item.code.split("-")[-1])
                        next_seq = last_seq + 1
                    except:
                        next_seq = 1
                else:
                    next_seq = 1
                seq_part = str(next_seq).zfill(4)
                # random_part = str(random.randint(1000, 9999))
                base_code = f"BOQI-{prefix}-{date_part}-{seq_part}"
                candidate = base_code
                suffix = 1
                while BOQHeaderLineItem.objects.filter(code=candidate).exists():
                    candidate = f"{base_code}-{suffix}"
                    suffix += 1
                self.code = candidate

        super().save(*args, **kwargs)