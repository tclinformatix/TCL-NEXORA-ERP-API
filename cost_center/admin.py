from django.contrib import admin
from .models import *
# Register your models here.

@admin.register(CostCenterType)
class CostCenterTypeAdmin(admin.ModelAdmin):
    list_display=[
        'id','company','type_name'
    ]
    list_filter=[
        'company'
    ]
@admin.register(CostCenter)
class CostCenterAdmin(admin.ModelAdmin):
    list_display=[
        'id','cost_center_type','cost_center_location',
        'cost_center_name','center_kind','cost_center_project','manager','short_name',
    ]
    list_filter=[
        'cost_center_type','center_kind'
    ]
    readonly_fields=['id']
