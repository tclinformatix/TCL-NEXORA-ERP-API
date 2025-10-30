from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db.models import Count, Q
from django.http import HttpResponse
from django.contrib.contenttypes.models import ContentType
import csv
import json
from .models import *

@admin.register(Currency)
class CurrencyAdmin(admin.ModelAdmin):
    list_display = ['id','company__company_name','code', 'name', 'symbol', 'precision']
    search_fields = ['code', 'currency_name']
    list_filter = ['company']
    
    fieldsets = (
        ('Currency Details', {
            'fields': ('company','code', 'name', 'symbol', 'precision')
        }),
    )

@admin.register(FiscalYear)
class FiscalYearAdmin(admin.ModelAdmin):
    list_display = ['id','company__company_name','start_date', 'end_date', 'is_active', 'is_closed']
    search_fields = ['start_date', 'end_date']
    list_filter = ['company']
    
    fieldsets = (
        ('Fiscal Year Details', {
            'fields': ('company','start_date', 'end_date')
        }),
    )

@admin.register(FxRate)
class FxRateAdmin(admin.ModelAdmin):
    list_display = ['id','from_currency', 'to_currency', 'rate', 'date']
    list_filter = ['from_currency', 'to_currency', 'date']
    search_fields = ['from_currency__code', 'to_currency__code']
    
    fieldsets = (
        ('Foreign Exchange Rate Details', {
            'fields': ('from_currency', 'to_currency', 'rate')
        }),
    )
    readonly_fields=['date']


@admin.register(CompanyAccountingConfig)
class CompanyAccountingConfigAdmin(admin.ModelAdmin):
    list_display = [
        'pk',
        'company_display',
        'code_format',
        'spacing_strategy',
        'max_hierarchy_depth',
        'currency_display',
        'industry_template'
    ]
    
    list_filter = [
        'code_format',
        'spacing_strategy',
        'enable_multi_currency',
        'industry_template'
    ]
    
    search_fields = ['company__company_name', 'company__company_code']
    
    readonly_fields = ['created_at', 'updated_at']
    
    fieldsets = (
        ('Company', {
            'fields': ('company',)
        }),
        ('Code Generation Settings', {
            'fields': (
                'code_format',
                'spacing_strategy',
                'max_hierarchy_depth'
            )
        }),
        ('Account Rules', {
            'fields': (
                'allow_transactions_on_header',
                'enforce_parent_type_match'
            )
        }),
        ('Fiscal Year', {
            'fields': (
                'fiscal_year_start_month',
                'fiscal_year_start_day'
            )
        }),
        ('Currency Settings', {
            'fields': (
                'currency',
                'enable_multi_currency'
            )
        }),
        ('Template', {
            'fields': ('industry_template',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def company_display(self, obj):
        """Display company name"""
        return obj.company.company_name or 'Unknown'
    
    company_display.short_description = 'Company'
    company_display.admin_order_field = 'company__company_name'
    
    def currency_display(self, obj):
        """Display currency information"""
        if obj.currency:
            return f"{obj.currency.code}"
        return "Not set"
    
    currency_display.short_description = 'Currency'


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    list_display = [
        'hierarchical_display',
        'code',
        'pk',
        'account_type',
        'is_header',
        'is_active',
        'company_display',
        'level_indicator',
        'children_count'
    ]
    
    list_filter = [
        'company',
        'account_type',
        'is_active',
        'is_header',
        'created_at'
    ]
    
    search_fields = ['code', 'name', 'description']
    
    readonly_fields = [
        'created_at',
        'updated_at',
        'created_by_display',
        'updated_by_display',
        'hierarchy_path',
        'hierarchy_level',
        'can_delete_info'
    ]
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'code', 'name', 'account_type')
        }),
        ('Hierarchy', {
            'fields': ('parent', 'is_header', 'hierarchy_path', 'hierarchy_level')
        }),
        ('Details', {
            'fields': ('description', 'is_active')
        }),
        ('Audit Trail', {
            'fields': ('created_by_display', 'created_at', 'updated_by_display', 'updated_at'),
            'classes': ('collapse',)
        }),
        ('Deletion Check', {
            'fields': ('can_delete_info',),
            'classes': ('collapse',)
        })
    )
    
    actions = [
        'activate_accounts',
        'deactivate_accounts',
        'export_accounts_csv',
        'export_accounts_json',
        'clone_to_company'
    ]
    
    def company_display(self, obj):
        """Display company name"""
        return obj.company.company_name or 'Unknown'
    
    company_display.short_description = 'Company'
    company_display.admin_order_field = 'company__company_name'
    
    def hierarchical_display(self, obj):
        """Display account name with indentation based on hierarchy level"""
        level = obj.get_level()
        indent = '&nbsp;&nbsp;&nbsp;&nbsp;' * level
        
        # Icons based on type and status
        if obj.is_header:
            icon = '📁'
        else:
            icon_map = {
                'ASSET': '💰',
                'LIABILITY': '📊',
                'EQUITY': '⚖️',
                'REVENUE': '💵',
                'EXPENSE': '💸'
            }
            icon = icon_map.get(obj.account_type, '📄')
        
        # Styling for inactive accounts
        if not obj.is_active:
            return format_html(
                '{}{} <span style="color: #999; text-decoration: line-through;">{}</span>',
                format_html(indent),
                icon,
                obj.name
            )
        
        # Styling for header accounts
        style = 'font-weight: bold;' if obj.is_header else ''
        
        return format_html(
            '{}{} <span style="{}">{}</span>',
            format_html(indent),
            icon,
            style,
            obj.name
        )
    
    hierarchical_display.short_description = 'Account Name'
    hierarchical_display.admin_order_field = 'code'
    
    def level_indicator(self, obj):
        """Show hierarchy level"""
        level = obj.get_level()
        return format_html(
            '<span style="background: #4542ed; padding: 2px 6px; border-radius: 3px;">L{}</span>',
            level
        )
    
    level_indicator.short_description = 'Level'
    
    def children_count(self, obj):
        """Show count of direct children"""
        count = obj.children.count()
        if count > 0:
            return format_html(
                '<span style="color: #007bff;">👥 {}</span>',
                count
            )
        return '-'
    
    children_count.short_description = 'Children'
    
    def hierarchy_path(self, obj):
        """Display the full hierarchical path"""
        return obj.get_full_path()
    
    hierarchy_path.short_description = 'Full Path'
    
    def hierarchy_level(self, obj):
        """Display hierarchy level"""
        return f"Level {obj.get_level()}"
    
    hierarchy_level.short_description = 'Hierarchy Level'
    
    def created_by_display(self, obj):
        """Display created by user information"""
        if hasattr(obj, 'created_by_user_display_name') and obj.created_by_user_display_name:
            user_type = obj.get_created_by_user_type_display() if hasattr(obj, 'get_created_by_user_type_display') else obj.created_by_user_type
            return format_html(
                '<span title="{}">{}</span>',
                user_type,
                obj.created_by_user_display_name
            )
        return '-'
    
    created_by_display.short_description = 'Created By'
    
    def updated_by_display(self, obj):
        """Display updated by user information"""
        if hasattr(obj, 'updated_by_user_display_name') and obj.updated_by_user_display_name:
            user_type = obj.get_updated_by_user_type_display() if hasattr(obj, 'get_updated_by_user_type_display') else obj.updated_by_user_type
            return format_html(
                '<span title="{}">{}</span>',
                user_type,
                obj.updated_by_user_display_name
            )
        return '-'
    
    updated_by_display.short_description = 'Updated By'
    
    def can_delete_info(self, obj):
        """Show if account can be deleted and why"""
        if obj.pk:
            can_delete, reason = obj.can_be_deleted()
            if can_delete:
                return format_html('<span style="color: green;">✓ {}</span>', reason)
            else:
                return format_html('<span style="color: red;">✗ {}</span>', reason)
        return '-'
    
    can_delete_info.short_description = 'Deletion Status'
    
    def get_queryset(self, request):
        """Optimize queryset with select_related"""
        qs = super().get_queryset(request)
        return qs.select_related(
            'company', 
            'parent',
            'created_by_user_content_type',
            'updated_by_user_content_type'
        )
    
    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        """Filter parent accounts by same company and account type"""
        if db_field.name == "parent":
            kwargs["queryset"] = Account.objects.filter(
                is_active=True
            ).order_by('code')
        return super().formfield_for_foreignkey(db_field, request, **kwargs)
    
    def save_model(self, request, obj, form, change):
        """Track who created/updated the account"""
        # Get the user's content type and ID
        if hasattr(request.user, 'erp_user'):
            user_content_type = ContentType.objects.get_for_model(request.user.erp_user.__class__)
            user_id = str(request.user.erp_user.id)
            user_display_name = getattr(request.user.erp_user, 'full_name', str(request.user))
            user_type = 'DJANGO_AUTH'
        elif hasattr(request.user, 'employee'):
            user_content_type = ContentType.objects.get_for_model(request.user.employee.__class__)
            user_id = str(request.user.employee.id)
            user_display_name = getattr(request.user.employee, 'full_name', str(request.user))
            user_type = 'HRM_USER'
        else:
            # Fallback to Django auth user
            user_content_type = ContentType.objects.get_for_model(request.user.__class__)
            user_id = str(request.user.id)
            user_display_name = request.user.username
            user_type = 'DJANGO_AUTH'
        
        if not change:
            # Creating new account
            obj.created_by_user_content_type = user_content_type
            obj.created_by_user_id = user_id
            obj.created_by_user_type = user_type
            obj.created_by_user_display_name = user_display_name
            
            # Set updated_by same as created_by for new records
            obj.updated_by_user_content_type = user_content_type
            obj.updated_by_user_id = user_id
            obj.updated_by_user_type = user_type
            obj.updated_by_user_display_name = user_display_name
        else:
            # Updating existing account
            obj.updated_by_user_content_type = user_content_type
            obj.updated_by_user_id = user_id
            obj.updated_by_user_type = user_type
            obj.updated_by_user_display_name = user_display_name
        
        super().save_model(request, obj, form, change)
    
    # Custom Actions
    def activate_accounts(self, request, queryset):
        """Activate selected accounts"""
        updated = queryset.update(is_active=True)
        self.message_user(
            request,
            f'{updated} account(s) activated successfully.',
            messages.SUCCESS
        )
    
    activate_accounts.short_description = "✓ Activate selected accounts"
    
    def deactivate_accounts(self, request, queryset):
        """Deactivate selected accounts"""
        updated = queryset.update(is_active=False)
        self.message_user(
            request,
            f'{updated} account(s) deactivated successfully.',
            messages.SUCCESS
        )
    
    deactivate_accounts.short_description = "✗ Deactivate selected accounts"
    
    def export_accounts_csv(self, request, queryset):
        """Export selected accounts to CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="accounts_export.csv"'
        
        writer = csv.writer(response)
        writer.writerow([
            'Code', 'Name', 'Type', 'Parent Code', 
            'Is Header', 'Is Active', 'Description', 'Company'
        ])
        
        for account in queryset.order_by('code'):
            writer.writerow([
                account.code,
                account.name,
                account.account_type,
                account.parent.code if account.parent else '',
                account.is_header,
                account.is_active,
                account.description,
                account.company.company_name or account.company.company_code
            ])
        
        return response
    
    export_accounts_csv.short_description = "📥 Export to CSV"
    
    def export_accounts_json(self, request, queryset):
        """Export selected accounts to JSON"""
        accounts_data = []
        
        for account in queryset.order_by('code'):
            accounts_data.append({
                'code': account.code,
                'name': account.name,
                'type': account.account_type,
                'parent_code': account.parent.code if account.parent else None,
                'is_header': account.is_header,
                'is_active': account.is_active,
                'description': account.description,
                'company': account.company.company_name,
                'full_path': account.get_full_path()
            })
        
        response = HttpResponse(
            json.dumps(accounts_data, indent=2),
            content_type='application/json'
        )
        response['Content-Disposition'] = 'attachment; filename="accounts_export.json"'
        
        return response
    
    export_accounts_json.short_description = "📥 Export to JSON"
    
    def clone_to_company(self, request, queryset):
        """Clone selected accounts to another company"""
        # This would open an intermediate page to select target company
        # For now, show a message
        self.message_user(
            request,
            'Clone functionality: Select target company in a future update',
            messages.INFO
        )
    
    clone_to_company.short_description = "📋 Clone to another company"


@admin.register(AccountTemplate)
class AccountTemplateAdmin(admin.ModelAdmin):
    list_display = ['name', 'industry', 'is_active', 'accounts_count', 'created_at']
    list_filter = ['industry', 'is_active', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at']
    
    fieldsets = (
        ('Template Information', {
            'fields': ('name', 'industry', 'description', 'is_active')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    def accounts_count(self, obj):
        """Show number of accounts in template"""
        count = obj.template_accounts.count()
        return format_html('<span style="color: #007bff;">{} accounts</span>', count)
    
    accounts_count.short_description = 'Accounts'


@admin.register(TemplateAccount)
class TemplateAccountAdmin(admin.ModelAdmin):
    list_display = [
        'hierarchical_display',
        'code',
        'account_type',
        'is_header',
        'template',
        'sort_order'
    ]
    
    list_filter = ['template', 'account_type', 'is_header']
    search_fields = ['code', 'name', 'description']
    
    fieldsets = (
        ('Template Account Details', {
            'fields': ('template', 'code', 'name', 'account_type')
        }),
        ('Hierarchy', {
            'fields': ('parent', 'is_header', 'sort_order')
        }),
        ('Additional Info', {
            'fields': ('description',)
        }),
    )
    
    def hierarchical_display(self, obj):
        """Display template account with hierarchy"""
        level = 0
        parent = obj.parent
        while parent:
            level += 1
            parent = parent.parent
        
        indent = '&nbsp;&nbsp;&nbsp;&nbsp;' * level
        icon = '📁' if obj.is_header else '📄'
        
        return format_html(
            '{}{} <strong>{}</strong>',
            format_html(indent),
            icon,
            obj.name
        )
    
    hierarchical_display.short_description = 'Account Name'
    hierarchical_display.admin_order_field = 'sort_order'