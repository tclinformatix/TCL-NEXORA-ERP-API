from django.db import models
from accounting.models import Account
from snapshot.models import CompanyModelSnapShot
import uuid
# Create your models here.

class UnitOfMeasure(models.Model):
    
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    name=models.CharField(null=False,blank=False,max_length=100)
    symbol=models.CharField(null=False,blank=False,max_length=100)
    
    class Meta:
        verbose_name='Unit of Measure'
    
    def __str__(self):
        return f"{self.symbol} - {self.name}"


class ItemCategory(models.Model):
    
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    code=models.CharField(max_length=50,unique=True)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    
    name=models.CharField(max_length=100)
    parent=models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT,related_name='children_item_category')
    
    # Valuation method of Item category. Default-Weighted Average
    valuation_method = models.CharField(
        max_length=30,
        choices=[("WEIGHTED_AVG", "Weighted Average"), ("FIFO", "FIFO")],
        default="WEIGHTED_AVG",
    )
    
    # Ledger Integration
    inventory_account=models.ForeignKey(
        Account,null=True,blank=True,on_delete=models.PROTECT,related_name='inventory_item_categories'
    )
    # Cost of Goods Sold (COGS) account
    cogs_account=models.ForeignKey(
        Account,null=True,blank=True,on_delete=models.PROTECT,related_name='cogs_item_categories'
    )
    
    adjustment_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT,
        related_name="inventory_adjustment_categories"
    )

    is_active = models.BooleanField(default=True)
    category_priority=models.IntegerField(null=False,blank=False,default=0)
    
    class Meta:
        verbose_name="Item Category"
        verbose_name_plural="Item Categories"
        ordering=['-category_priority']

    def __str__(self):
        return f"Item Category ({self.company.company_name}): {self.name} | Code: {self.code}"
    
class ItemSubCategory(models.Model):
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    category=models.ForeignKey(ItemCategory,null=False,blank=False,on_delete=models.PROTECT,related_name='subcategories')
    name=models.CharField(max_length=100)
    
    class Meta:
        verbose_name="Item Sub-Category"
        verbose_name_plural="Item Sub-Categories"
        
    def __str__(self):
        return f"Item Sub Category: {self.name} | Category: {self.category.name}"



class Item(models.Model):
    id=models.UUIDField(primary_key=True,null=False,blank=False,default=uuid.uuid4)
    sku=models.CharField(null=False,blank=False,max_length=30)
    company=models.ForeignKey(CompanyModelSnapShot,null=False,blank=False,on_delete=models.PROTECT)
    sub_category=models.ForeignKey(ItemSubCategory,null=False,blank=False,on_delete=models.PROTECT,related_name='items')
        
    name=models.CharField(null=False,blank=False,max_length=200)
    
    # Unit of measure
    base_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='base_uom')
    purchase_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='purchase_uom')
    sale_uom=models.ForeignKey(UnitOfMeasure,null=False,blank=False,on_delete=models.PROTECT,related_name='sale_uom')
    
    is_stock_item=models.BooleanField(default=False)
    is_consumable=models.BooleanField(default=False) #In KGECOM ERP is stock item=is_consumable. Merge accordingly
    is_service=models.BooleanField(default=False)
    is_producible = models.BooleanField(default=False)  # RMC/Asphalt FG items
    is_tool = models.BooleanField(default=False)        # returnable tools/equipment
    
    min_stock_level = models.DecimalField(max_digits=16, decimal_places=3, default=0)
    reorder_qty = models.DecimalField(max_digits=16, decimal_places=3, default=0)

    is_batch_tracked = models.BooleanField(default=False)
    is_serial_tracked = models.BooleanField(default=False)

    is_active = models.BooleanField(default=True)
    
    class Meta:
        verbose_name="Item"
        verbose_name_plural="Items"
    
    def __str__(self):
        return f"Item ({self.company.company_name}): {self.name} | Category: {self.sub_category.category.name} | Sub-Category: {self.sub_category.name} | SKU: {self.sku}"
