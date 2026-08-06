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
        # Ensure unique combination of project, work
        unique_together = [['project', 'project_work']]
    
    def clean(self):
        """Validate BOQ Header data"""
        # Validate that project_work belongs to the project
        if self.project_work and self.project:
            if self.project_work.project != self.project:
                raise ValidationError({
                    'project_work': 'Project work must belong to the selected project.'
                })

    
    def save(self, *args, **kwargs):
        """Auto-generate code if not provided"""
        if not self.code:
            # Whole save runs inside one transaction so the row lock
            # generate_boq_header_code() takes is held until this INSERT
            # actually lands — see boq_management/utils.py.
            with transaction.atomic():
                self.code = generate_boq_header_code(self)
                self.full_clean()
                super().save(*args, **kwargs)
            return
        self.full_clean()
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"BOQ Header | {self.code} | {self.title} | Status: {self.get_status_display()}"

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
                project = boq_header.project
                raw_short_name = project.short_name or project.project_name or 'PRJ'
                project_short_name = raw_short_name.strip().upper()
                prefix = "-".join(project_short_name.split("-")[:2])
                date_part = now().strftime("%m%y")
                base_prefix = f"BOQI-{prefix}-{date_part}-"

                last_item = BOQHeaderLineItem.objects.select_for_update().filter(
                    boq_header=boq_header,
                    code__startswith=base_prefix,
                ).order_by("-code").first()

                if last_item and last_item.code:
                    try:
                        last_seq = int(last_item.code[len(base_prefix):].split("-")[0])
                        next_seq = last_seq + 1
                    except (ValueError, TypeError):
                        next_seq = 1
                else:
                    next_seq = 1

                candidate = f"{base_prefix}{str(next_seq).zfill(4)}"
                while BOQHeaderLineItem.objects.filter(code=candidate).exists():
                    next_seq += 1
                    candidate = f"{base_prefix}{str(next_seq).zfill(4)}"
                self.code = candidate
                # INSERT happens while the lock above is still held, closing
                # the race the lock exists to prevent.
                super().save(*args, **kwargs)
            return

        super().save(*args, **kwargs)