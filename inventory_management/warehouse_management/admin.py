from django.contrib import admin
from .models import Warehouse, BinLocation


class BinLocationInline(admin.TabularInline):
    model = BinLocation
    extra = 0
    fields = ['code', 'name', 'is_active']
    readonly_fields = ['code']
    show_change_link = True


@admin.register(Warehouse)
class WarehouseAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'warehouse_type', 'project', 'cost_center', 'is_active', 'id']
    list_filter = ['warehouse_type', 'is_active', 'project', 'cost_center']
    search_fields = ['name', 'code', 'project__project_name', 'cost_center__cost_center_name']
    readonly_fields = ['id', 'code']
    inlines = [BinLocationInline]
    fieldsets = (
        (None, {
            'fields': ('id', 'code', 'name', 'warehouse_type', 'is_active')
        }),
        ('Links', {
            'fields': ('project', 'cost_center')
        }),
        ('Details', {
            'fields': ('address',)
        }),
    )


@admin.register(BinLocation)
class BinLocationAdmin(admin.ModelAdmin):
    list_display = ['code', 'name', 'warehouse', 'is_active', 'id']
    list_filter = ['is_active', 'warehouse']
    search_fields = ['name', 'code', 'warehouse__name', 'warehouse__code']
    readonly_fields = ['id', 'code']
    fieldsets = (
        (None, {
            'fields': ('id', 'code', 'name', 'warehouse', 'is_active')
        }),
    )
