from django.contrib import admin
from snapshot.models import CompanyModelSnapShot,LocationModelSnapshot,EmployeeModelSnapshot
# Register your models here.
@admin.register(CompanyModelSnapShot)
class CompanySnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'company_name',
        'reference_id',
        'company_type',
        'company_status',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'company_type', 'company_status', 'reference_source']
    search_fields = ['company_name', 'company_legal_name', 'reference_id']
    readonly_fields = [
        'id',
        'reference_id',
        'reference_source',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']


@admin.register(LocationModelSnapshot)
class LocationSnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'id',
        'reference_id',
        'reference_source',
        'location_name',
        'location_code',
        'location_type',
        'company_name',
        'city',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'location_type', 'reference_source']
    search_fields = [
        'location_name',
        'location_code',
        'company_name',
        'reference_id',
        'city'
    ]
    readonly_fields = [
        'id',
        'reference_id',
        'reference_source',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']


@admin.register(EmployeeModelSnapshot)
class EmployeeSnapshotAdmin(admin.ModelAdmin):
    list_display = [
        'employee_id',
        'employee_full_name',
        'employee_status',
        'company_name',
        'health',
        'last_synced_at'
    ]
    list_filter = ['health', 'employee_status']
    search_fields = [
        'employee_id',
        'employee_full_name',
        'employee_first_name',
        'employee_last_name',
        'company_name'
    ]
    readonly_fields = [
        'employee_id',
        'last_updated_at',
        'last_synced_at',
        'created_at'
    ]
    ordering = ['-last_synced_at']