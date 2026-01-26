from django.contrib import admin
from django.utils.html import format_html
from django.http import HttpResponse

from .models import Supplier

import csv
from datetime import datetime


@admin.register(Supplier)
class SupplierAdmin(admin.ModelAdmin):
    """Admin interface for Supplier model"""

    list_display = [
        'id_short',
        'supplier_name',
        'company_name',
        'contact_no',
        'email',
        'country_display',
        'foreign_badge',
        'bank_name',
        'created_at',
    ]

    list_filter = [
        'company',
        'is_a_foreign_supplier',
        'country',
        'created_at',
    ]

    search_fields = [
        'supplier_name',
        'contact_no',
        'email',
        'representative',
        'account_no',
        'tin_no',
        'bin_no',
    ]

    readonly_fields = [
        'id',
        'created_at',
        'created_by',
    ]

    list_per_page = 50

    ordering = ['company', 'supplier_name']

    actions = ['export_as_csv']

    fieldsets = (
        ('Basic Information', {
            'fields': (
                'id',
                'company',
                'supplier_name',
                'is_a_foreign_supplier',
            )
        }),
        ('Contact Information', {
            'fields': (
                'contact_no',
                'email',
                'representative',
                'country',
                'office_address',
            )
        }),
        ('Bank Account Information', {
            'fields': (
                'bank_name',
                'branch_name',
                'account_name',
                'account_no',
                'bank_routing_no',
            )
        }),
        ('Business Information', {
            'fields': (
                'tin_no',
                'bin_no',
            ),
            'classes': ('collapse',)
        }),
        ('Audit Information', {
            'fields': (
                'created_at',
                'created_by',
            ),
            'classes': ('collapse',)
        }),
    )

    def id_short(self, obj):
        """Display shortened UUID"""
        return format_html(
            '<code title="{}">{}</code>',
            str(obj.id),
            str(obj.id)[:8]
        )
    id_short.short_description = 'ID'
    id_short.admin_order_field = 'id'

    def company_name(self, obj):
        """Display company name"""
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'

    def country_display(self, obj):
        """Display country"""
        return obj.country or '-'
    country_display.short_description = 'Country'
    country_display.admin_order_field = 'country'

    def foreign_badge(self, obj):
        """Display foreign supplier badge"""
        if obj.is_a_foreign_supplier:
            return format_html(
                '<span style="background-color: #17a2b8; color: white; padding: 3px 8px; '
                'border-radius: 3px; font-size: 11px;">🌍 Foreign</span>'
            )
        return format_html(
            '<span style="background-color: #28a745; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px;">🏠 Local</span>'
        )
    foreign_badge.short_description = 'Type'
    foreign_badge.admin_order_field = 'is_a_foreign_supplier'
    
    def save_model(self, request, obj, form, change):
        """Auto-set created_by when creating from admin"""
        if not change:  # Only on create
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def export_as_csv(self, request, queryset):
        """Export selected suppliers as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=suppliers_{datetime.now().strftime("%Y%m%d_%H%M%S")}.csv'

        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Company', 'Supplier Name', 'Contact No', 'Email',
            'Representative', 'Country', 'Office Address', 'Is Foreign',
            'Bank Name', 'Branch Name', 'Account Name', 'Account No',
            'Bank Routing No', 'TIN No', 'BIN No', 'Created At', 'Created By'
        ])

        for obj in queryset.select_related('company', 'created_by'):
            writer.writerow([
                str(obj.id),
                obj.company.company_name if obj.company else '',
                obj.supplier_name,
                obj.contact_no or '',
                obj.email or '',
                obj.representative or '',
                obj.country or '',
                obj.office_address,
                'Yes' if obj.is_a_foreign_supplier else 'No',
                obj.bank_name,
                obj.branch_name,
                obj.account_name,
                obj.account_no,
                obj.bank_routing_no,
                obj.tin_no or '',
                obj.bin_no or '',
                obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else '',
                obj.created_by.username if obj.created_by else '',
            ])

        return response
    export_as_csv.short_description = 'Export selected as CSV'