from django.db import models
from inventory_management.models import Item,UnitOfMeasure
from project_management.boq_management.models import BOQHeader
import uuid

class BOQBudgetingHeader(models.Model):
    
    BOQ_BUDGETING_STATUS_CHOICES=(
        ('draft', 'Draft'),
        ('pending', 'Pending'),
        ('approved', 'Approved')
    )
    
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    boq_header=models.ForeignKey(BOQHeader,null=False,blank=False,on_delete=models.PROTECT)

    status = models.CharField(
        choices=BOQ_BUDGETING_STATUS_CHOICES, 
        max_length=15,
        default='draft'
    )
    
    class Meta:
        verbose_name="BOQ Budgeting"
        verbose_name_plural="BOQ Budgetings"
    
    def __str__(self):
        return f"{self.id}"
    
class BOQBudgetingLine(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    boq_budgeting_header=models.ForeignKey(BOQBudgetingHeader,null=False,blank=False,on_delete=models.PROTECT)
    
    item=models.ForeignKey(Item,null=False,blank=False,on_delete=models.PROTECT)
    quantity=models.DecimalField(null=False,blank=False,decimal_places=4,max_digits=16)
    unit=models.ForeignKey(UnitOfMeasure,null=False,on_delete=models.PROTECT)
    unit_price=models.DecimalField(null=False,blank=False,decimal_places=2,max_digits=16)
    
    consumption=models.DecimalField(null=False,blank=False,decimal_places=4,max_digits=16)
    
    class Meta:
        verbose_name="BOQ Budgeting Line"
        verbose_name_plural="BOQ Budgeting Lines"
        ordering=['-item__category__category_priority']
    
    def __str__(self):
        return f"BOQ Budgeting Line: {self.item.name} | Quantity: {self.quantity} | Unit: {self.unit.name} | Unit Price: {self.unit_price}"
    
    