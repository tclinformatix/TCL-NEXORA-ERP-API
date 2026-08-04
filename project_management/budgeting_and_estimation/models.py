from django.db import models
from snapshot.models import EmployeeModelSnapshot
from inventory_management.models import Item,UnitOfMeasure
from project_management.boq_management.models import BOQHeaderLineItem
import uuid
from system_manager.utils.model_utils import ModelSettings
from decimal import Decimal

class BOQBudgetingHeader(models.Model):
    
    BOQ_BUDGETING_STATUS_CHOICES=(
        ('draft', 'Draft'), #all edit
        ('submitted','Submitted'), #view only here and after
        ('approved', 'Approved'),
        ('rejected','Rejected'),
        ('deleted','Deleted')
    )
    
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    boq_header_line=models.ForeignKey(BOQHeaderLineItem,null=True,blank=True,on_delete=models.PROTECT)

    title = models.CharField(null=False, blank=False, max_length=100)
    
    status = models.CharField(
        choices=BOQ_BUDGETING_STATUS_CHOICES, 
        max_length=15,
        default='draft'
    )
    vat = models.DecimalField(null=False,blank=False,decimal_places=ModelSettings.DECIMAL_PLACES,max_digits=ModelSettings.DECIMAL_MAX_DIGIT,default=Decimal('0.00'))
    
    created_by=models.ForeignKey(EmployeeModelSnapshot,null=False,blank=False,on_delete=models.PROTECT)
    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        verbose_name="BOQ Budgeting"
        verbose_name_plural="BOQ Budgetings"
    
    def __str__(self):
        return f"{self.id}"

class BOQBudgetVersion(models.Model):

    BOQ_BUDGETING_VERSION_STATUS_CHOICES=(
        ('draft', 'Draft'), #all edit
        ('submitted','Submitted'), #view only here and after
        ('approved', 'Approved'),
        ('rejected','Rejected'),
        ('deleted','Deleted'),
        ('revised','Revised'),
        ('superseded','Superseded'),
    )

    budget_header=models.ForeignKey(BOQBudgetingHeader,null=False,blank=False,on_delete=models.CASCADE,related_name='boq_budget_versions')
    version_no=models.IntegerField(null=False,blank=False,default=1)
    version_status = models.CharField(choices=BOQ_BUDGETING_VERSION_STATUS_CHOICES, max_length=15,default='draft')
    description=models.TextField(null=True,blank=True)
    
    created_by=models.ForeignKey(EmployeeModelSnapshot,null=False,blank=False,on_delete=models.PROTECT)
    created_at=models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        verbose_name="BOQ Budget Version"
        verbose_name_plural="BOQ Budget Versions"
    
    def __str__(self):
        line = self.budget_header.boq_header_line if self.budget_header else None
        boq = line.boq_header if line else None
        project_name = boq.project.project_name if boq and boq.project else 'N/A'
        boq_pk = boq.pk if boq else 'N/A'
        header_pk = self.budget_header.pk if self.budget_header else 'N/A'
        return (
            f"BOQ Budget Version: {self.version_no} | "
            f"Project: {project_name} | "
            f"Budget Header: {header_pk} | "
            f"BOQ Header: {boq_pk}"
        )

    def get_notification_id(self):
        return self.budget_header.pk
    
    def get_approval_version(self):
        """Return the version that holds active approvals.
        After rejection a new draft is auto-created, so find the most recent
        version that actually has approvals rather than assuming version_no - 1."""
        from django.contrib.contenttypes.models import ContentType
        from system_manager.signatory_layer.models import ERPSignatoryApproval

        content_type = ContentType.objects.get_for_model(self)

        # If this version already has approvals, use it directly
        has_approvals = ERPSignatoryApproval.objects.filter(
            task_content_type=content_type,
            task_object_id=str(self.pk)
        ).exists()
        if has_approvals:
            return self

        all_versions = BOQBudgetVersion.objects.filter(
            budget_header=self.budget_header
        ).order_by('-version_no')

        for version in all_versions:
            if version.pk == self.pk:
                continue
            version_has_approvals = ERPSignatoryApproval.objects.filter(
                task_content_type=content_type,
                task_object_id=str(version.pk)
            ).exists()
            if version_has_approvals:
                return version

        return self

class BOQBudgetingLine(models.Model):
    
    BOQ_ITEM_TYPE=( 
        ('raw_material','Raw Material'),
        ('service','Service'),
        ('overhead','Overhead')
    )
    
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    boq_budgeting_header=models.ForeignKey(BOQBudgetingHeader,null=False,blank=False,on_delete=models.PROTECT,related_name='boq_budgeting_header')
    version_id=models.ForeignKey(BOQBudgetVersion,null=False,blank=False,on_delete=models.PROTECT)
    
    boq_item_type=models.CharField(null=True,blank=True,max_length=20,choices=BOQ_ITEM_TYPE) #it should be mandatory in frontend
    boq_item=models.ForeignKey(Item,null=False,blank=False,on_delete=models.PROTECT)
    planned_quantity=models.DecimalField(null=False,blank=False,decimal_places=ModelSettings.DECIMAL_PLACES,max_digits=ModelSettings.DECIMAL_MAX_DIGIT)
    unit=models.ForeignKey(UnitOfMeasure,null=False,on_delete=models.PROTECT)
    planned_rate=models.DecimalField(null=False,blank=False,decimal_places=ModelSettings.DECIMAL_PLACES,max_digits=ModelSettings.DECIMAL_MAX_DIGIT)
    
    # Derived from planned_quantity x planned_rate when not supplied — see
    # BOQBudgetingLineCreateSerializer.validate() / ...UpdateSerializer.validate().
    planned_cost=models.DecimalField(null=False,blank=False,decimal_places=ModelSettings.DECIMAL_PLACES,max_digits=ModelSettings.DECIMAL_MAX_DIGIT)
    
    consumption=models.DecimalField(null=False,blank=False,decimal_places=ModelSettings.DECIMAL_PLACES,max_digits=ModelSettings.DECIMAL_MAX_DIGIT)
    created_at = models.DateTimeField(null=False,blank=False,auto_now_add=True)
    
    class Meta:
        verbose_name="BOQ Budgeting Line"
        verbose_name_plural="BOQ Budgeting Lines"
        ordering=['-boq_item__sub_category__category__category_priority']
    
    def __str__(self):
        return f"BOQ Budgeting Line: {self.boq_item.name} | Quantity: {self.planned_quantity} | Unit: {self.unit.name} | Unit Price: {self.planned_rate}"
    
    