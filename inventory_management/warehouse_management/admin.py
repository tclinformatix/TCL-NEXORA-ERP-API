from django.contrib import admin
from django.utils.html import format_html

from inventory_management.warehouse_management.models import Warehouse

@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display=[
        'name',
        'code',
        'warehouse_type',
        'project__project_name',
        'cost_center__cost_center_name',
        'is_active',
        'id'
    ]
    list_filter=[
        'project','cost_center','warehouse_type',
    ]
    search_fields=[
        'name','id','project__project_name',
        'cost_center__cost_center_name','code'
    ]
    
    