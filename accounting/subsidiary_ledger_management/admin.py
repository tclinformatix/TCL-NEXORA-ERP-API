from django.contrib import admin
from django.utils.html import format_html
from django.db.models import Sum
from django.utils.safestring import mark_safe
from django.http import HttpResponse

from accounting.constants import BALANCE_STATUSES

from .models import (
    SubsidiaryEntity,
    AccountSubLedgerPolicy,
    SubLedgerStrictness,
)

import csv
from datetime import datetime
from django.utils.timezone import localtime, now

# =====================================================
# SubsidiaryEntity Admin
# =====================================================

@admin.register(SubsidiaryEntity)
class SubsidiaryEntityAdmin(admin.ModelAdmin):
    """Admin interface for SubsidiaryEntity model"""
    
    list_display = [
        'id_short',
        'entity_type_badge',
        'code_display',
        'display_name',
        'company_name',
        'linked_object_display',
        'status_badge',
        'journal_lines_count',
        'created_at',
    ]
    
    list_filter = [
        'entity_type',
        'is_active',
        'company',
        'content_type',
        'created_at',
    ]
    
    search_fields = [
        'code',
        'display_name',
        'object_id',
        'company__company_name',
    ]
    
    readonly_fields = [
        'id',
        'created_at',
        'updated_at',
        'entity_details_panel',
        'journal_lines_panel',
    ]
    
    list_per_page = 50
    
    ordering = ['company', 'entity_type', 'code', '-created_at']
    
    actions = [
        'activate_entities',
        'deactivate_entities',
        'export_as_csv',
    ]
    
    fieldsets = (
        ('Entity Information', {
            'fields': (
                'id',
                'company',
                'entity_type',
                'code',
                'display_name',
            )
        }),
        ('Linked Object', {
            'fields': (
                'content_type',
                'object_id',
            ),
            'description': 'The operational object this entity represents (Supplier, Customer, Employee, etc.)'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Details & Statistics', {
            'fields': (
                'entity_details_panel',
                'journal_lines_panel',
            ),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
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
    
    def entity_type_badge(self, obj):
        """Display entity type with colored badge"""
        colors_map = {
            'SUPPLIER': '#28a745',
            'CUSTOMER': '#007bff',
            'EMPLOYEE': '#6610f2',
            'PROJECT': '#fd7e14',
            'EQUIPMENT': '#17a2b8',
        }
        icons_map = {
            'SUPPLIER': '🏭',
            'CUSTOMER': '👤',
            'EMPLOYEE': '👷',
            'PROJECT': '📋',
            'EQUIPMENT': '🔧',
        }
        color = colors_map.get(obj.entity_type, '#6c757d')
        icon = icons_map.get(obj.entity_type, '📦')
        
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px; font-weight: bold;">{} {}</span>',
            color,
            icon,
            obj.get_entity_type_display()
        )
    entity_type_badge.short_description = 'Type'
    entity_type_badge.admin_order_field = 'entity_type'
    
    def code_display(self, obj):
        """Display code with styling"""
        if obj.code:
            return format_html(
                '<code style="background: #e9ecef; padding: 2px 6px; '
                'border-radius: 3px; font-weight: bold;">{}</code>',
                obj.code
            )
        return format_html('<span style="color: #6c757d;">—</span>')
    code_display.short_description = 'Code'
    code_display.admin_order_field = 'code'
    
    def company_name(self, obj):
        """Display company name"""
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'
    
    def linked_object_display(self, obj):
        """Display linked object info"""
        if obj.content_type:
            model_name = f"{obj.content_type.app_label}.{obj.content_type.model}"
            return format_html(
                '<span title="{}"><code>{}</code> #{}</span>',
                model_name,
                obj.content_type.model.title(),
                obj.object_id[:8] if len(str(obj.object_id)) > 8 else obj.object_id
            )
        return format_html('<span style="color: #6c757d;">—</span>')
    linked_object_display.short_description = 'Linked Object'
    
    def status_badge(self, obj):
        """Display active/inactive status"""
        if obj.is_active:
            return format_html(
                '<span style="color: #28a745; font-weight: bold;">● Active</span>'
            )
        return format_html(
            '<span style="color: #dc3545; font-weight: bold;">● Inactive</span>'
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'is_active'
    
    def journal_lines_count(self, obj):
        """Display count of journal lines using this entity"""
        count = obj.journal_lines.count()
        posted_count = obj.journal_lines.filter(entry__status='POSTED').count()
        
        if count > 0:
            return format_html(
                '<span title="Total: {}, Posted: {}">{} <small style="color: #6c757d;">({})</small></span>',
                count, posted_count, count, posted_count
            )
        return format_html('<span style="color: #6c757d;">0</span>')
    journal_lines_count.short_description = 'Lines'
    
    def entity_details_panel(self, obj):
        """Display detailed entity information"""
        # Try to get the linked object
        linked_obj_str = "Unable to retrieve"
        try:
            if obj.entity_object:
                linked_obj_str = str(obj.entity_object)
        except Exception:
            pass
        
        html = f'''
        <div style="background: #e7f3ff; padding: 15px; border-radius: 5px; border-left: 4px solid #007bff;">
            <h3 style="margin-top: 0; color: #0056b3;">Entity Details</h3>
            
            <table style="width: 100%; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold; width: 30%;">Full ID:</td>
                    <td style="padding: 8px;"><code>{obj.id}</code></td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Entity Type:</td>
                    <td style="padding: 8px;">{obj.get_entity_type_display()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Code:</td>
                    <td style="padding: 8px;">{obj.code or '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Display Name:</td>
                    <td style="padding: 8px;">{obj.display_name or '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Company:</td>
                    <td style="padding: 8px;">{obj.company.company_name if obj.company else '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Content Type:</td>
                    <td style="padding: 8px;">{obj.content_type.app_label}.{obj.content_type.model if obj.content_type else '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Object ID:</td>
                    <td style="padding: 8px;"><code>{obj.object_id}</code></td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Linked Object:</td>
                    <td style="padding: 8px;">{linked_obj_str}</td>
                </tr>
            </table>
        </div>
        '''
        return mark_safe(html)
    entity_details_panel.short_description = 'Entity Details'
    
    def journal_lines_panel(self, obj):
        """Display journal lines statistics"""
        total_lines = obj.journal_lines.count()
        posted_lines = obj.journal_lines.filter(entry__status='POSTED').count()
        draft_lines = obj.journal_lines.filter(entry__status='DRAFT').count()
        
        # Calculate totals. Balance-bearing statuses (POSTED + REVERSED) rather than the
        # POSTED count above: the counts describe entry states, this is a balance, and a
        # reversal only nets to zero when both sides are summed.
        totals = obj.journal_lines.filter(entry__status__in=BALANCE_STATUSES).aggregate(
            total_debit=Sum('debit'),
            total_credit=Sum('credit')
        )
        total_debit = totals['total_debit'] or 0
        total_credit = totals['total_credit'] or 0
        net_balance = total_debit - total_credit
        
        balance_color = '#28a745' if net_balance >= 0 else '#dc3545'
        
        html = f'''
        <div style="background: #0B779E; padding: 15px; border-radius: 5px;">
            <h3 style="margin-top: 0; color: #fffff ;">Journal Lines Statistics</h3>
            
            <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; margin-bottom: 15px;">
                <div style="background: white; padding: 10px; border-radius: 3px; text-align: center;">
                    <div style="font-size: 24px; font-weight: bold; color: #007bff;">{total_lines}</div>
                    <div style="color: #6c757d;">Total Lines</div>
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px; text-align: center;">
                    <div style="font-size: 24px; font-weight: bold; color: #28a745;">{posted_lines}</div>
                    <div style="color: #6c757d;">Posted</div>
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px; text-align: center;">
                    <div style="font-size: 24px; font-weight: bold; color: #D9C716;">{draft_lines}</div>
                    <div style="color: #6c757d;">Draft</div>
                </div>
            </div>
            
            <h4>Posted Transactions Summary:</h4>
            <table style="width: 100%; background: white; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Total Debit:</td>
                    <td style="padding: 8px; text-align: right;">{total_debit:,.3f}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Total Credit:</td>
                    <td style="padding: 8px; text-align: right;">{total_credit:,.3f}</td>
                </tr>
                <tr style="background: #6418C7;">
                    <td style="padding: 8px; font-weight: bold;">Net Balance:</td>
                    <td style="padding: 8px; text-align: right; font-weight: bold; color: {balance_color};">{net_balance:,.3f}</td>
                </tr>
            </table>
        </div>
        '''
        return mark_safe(html)
    journal_lines_panel.short_description = 'Journal Lines'
    
    # Actions
    def activate_entities(self, request, queryset):
        """Activate selected entities"""
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} entity(ies) were successfully activated.')
    activate_entities.short_description = 'Activate selected entities'
    
    def deactivate_entities(self, request, queryset):
        """Deactivate selected entities"""
        # Check for posted journal lines
        with_posted = queryset.filter(journal_lines__entry__status='POSTED').distinct()
        if with_posted.exists():
            self.message_user(
                request,
                f'Warning: {with_posted.count()} entity(ies) have posted journal lines.',
                level='warning'
            )
        
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} entity(ies) were successfully deactivated.')
    deactivate_entities.short_description = 'Deactivate selected entities'
    
    def export_as_csv(self, request, queryset):
        """Export selected entities as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=subsidiary_entities_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.csv'
        
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Company', 'Entity Type', 'Code', 'Display Name',
            'Content Type', 'Object ID', 'Is Active',
            'Created At', 'Updated At'
        ])
        
        for obj in queryset:
            writer.writerow([
                str(obj.id),
                obj.company.company_name if obj.company else '',
                obj.get_entity_type_display(),
                obj.code,
                obj.display_name,
                f"{obj.content_type.app_label}.{obj.content_type.model}" if obj.content_type else '',
                obj.object_id,
                'Yes' if obj.is_active else 'No',
                obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else '',
                obj.updated_at.strftime('%Y-%m-%d %H:%M:%S') if obj.updated_at else '',
            ])
        
        return response
    export_as_csv.short_description = 'Export selected as CSV'


# =====================================================
# AccountSubLedgerPolicy Admin
# =====================================================

@admin.register(AccountSubLedgerPolicy)
class AccountSubLedgerPolicyAdmin(admin.ModelAdmin):
    """Admin interface for AccountSubLedgerPolicy model"""
    
    list_display = [
        'id_short',
        'account_display',
        'company_name',
        'strictness_badge',
        'allowed_types_display',
        'status_badge',
    ]
    
    list_filter = [
        'strictness',
        'is_active',
        'company',
        'allow_supplier',
        'allow_customer',
        'allow_employee',
        'allow_project',
        'allow_equipment',
    ]
    
    search_fields = [
        'account__code',
        'account__name',
        'company__company_name',
    ]
    
    readonly_fields = [
        'id',
        'policy_summary_panel',
    ]
    
    raw_id_fields = ['account']
    autocomplete_fields = ['company']
    
    list_per_page = 50
    
    ordering = ['company', 'account__code']
    
    actions = [
        'activate_policies',
        'deactivate_policies',
        'set_strictness_required',
        'set_strictness_optional',
        'export_as_csv',
    ]
    
    fieldsets = (
        ('Policy Information', {
            'fields': (
                'id',
                'company',
                'account',
                'strictness',
            )
        }),
        ('Allowed Entity Types', {
            'fields': (
                'allow_supplier',
                'allow_customer',
                'allow_employee',
                'allow_project',
                'allow_equipment',
            ),
            'description': 'Select which entity types can be used with this account.'
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Policy Summary', {
            'fields': ('policy_summary_panel',),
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
    
    def account_display(self, obj):
        """Display account with code and name"""
        if obj.account:
            return format_html(
                '<code style="background: #6418C7; padding: 2px 6px; border-radius: 3px;">{}</code> {}',
                obj.account.code,
                obj.account.name
            )
        return '-'
    account_display.short_description = 'Account'
    account_display.admin_order_field = 'account__code'
    
    def company_name(self, obj):
        """Display company name"""
        return obj.company.company_name if obj.company else '-'
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'
    
    def strictness_badge(self, obj):
        """Display strictness with colored badge"""
        if obj.strictness == SubLedgerStrictness.REQUIRED:
            return format_html(
                '<span style="background-color: #dc3545; color: white; padding: 3px 8px; '
                'border-radius: 3px; font-size: 11px; font-weight: bold;">⚠ REQUIRED</span>'
            )
        return format_html(
            '<span style="background-color: #6c757d; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px;">OPTIONAL</span>'
        )
    strictness_badge.short_description = 'Strictness'
    strictness_badge.admin_order_field = 'strictness'
    
    def allowed_types_display(self, obj):
        """Display allowed entity types as badges"""
        types = []
        colors = {
            'SUPPLIER': '#28a745',
            'CUSTOMER': '#007bff',
            'EMPLOYEE': '#6610f2',
            'PROJECT': '#fd7e14',
            'EQUIPMENT': '#17a2b8',
        }
        
        if obj.allow_supplier:
            types.append(('SUPPLIER', 'Sup'))
        if obj.allow_customer:
            types.append(('CUSTOMER', 'Cus'))
        if obj.allow_employee:
            types.append(('EMPLOYEE', 'Emp'))
        if obj.allow_project:
            types.append(('PROJECT', 'Prj'))
        if obj.allow_equipment:
            types.append(('EQUIPMENT', 'Eqp'))
        
        if not types:
            return format_html('<span style="color: #6c757d;">None</span>')
        
        badges = []
        for type_key, abbrev in types:
            color = colors.get(type_key, '#6c757d')
            badges.append(
                f'<span style="background-color: {color}; color: white; padding: 2px 5px; '
                f'border-radius: 3px; font-size: 10px; margin-right: 2px;">{abbrev}</span>'
            )
        
        return format_html(''.join(badges))
    allowed_types_display.short_description = 'Allowed Types'
    
    def status_badge(self, obj):
        """Display active/inactive status"""
        if obj.is_active:
            return format_html(
                '<span style="color: #28a745; font-weight: bold;">● Active</span>'
            )
        return format_html(
            '<span style="color: #dc3545; font-weight: bold;">● Inactive</span>'
        )
    status_badge.short_description = 'Status'
    status_badge.admin_order_field = 'is_active'
    
    def policy_summary_panel(self, obj):
        """Display policy summary"""
        allowed = obj.allowed_types()
        allowed_str = ', '.join(allowed) if allowed else 'All types (no restriction)'
        
        html = f'''
        <div style="background: #d4edda; padding: 15px; border-radius: 5px; border-left: 4px solid #28a745;">
            <h3 style="margin-top: 0; color: #155724;">Policy Summary</h3>
            
            <table style="width: 100%; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold; width: 30%;">Account:</td>
                    <td style="padding: 8px;">{obj.account.code} - {obj.account.name if obj.account else '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Account Type:</td>
                    <td style="padding: 8px;">{obj.account.get_account_type_display() if obj.account else '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Company:</td>
                    <td style="padding: 8px;">{obj.company.company_name if obj.company else '—'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Strictness:</td>
                    <td style="padding: 8px;">
                        <strong style="color: {'#dc3545' if obj.strictness == 'REQUIRED' else '#6c757d'};">
                            {obj.get_strictness_display()}
                        </strong>
                    </td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Allowed Types:</td>
                    <td style="padding: 8px;">{allowed_str}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Status:</td>
                    <td style="padding: 8px;">
                        <strong style="color: {'#28a745' if obj.is_active else '#dc3545'};">
                            {'Active' if obj.is_active else 'Inactive'}
                        </strong>
                    </td>
                </tr>
            </table>
            
            <div style="margin-top: 15px; padding: 10px; background: purple; border-radius: 3px;">
                <strong>Policy Rule:</strong><br/>
                {'Subsidiary entity tagging is <strong style="color: #dc3545;">mandatory</strong> for journal lines using this account.' if obj.strictness == 'REQUIRED' else 'Subsidiary entity tagging is <strong>optional</strong> for journal lines using this account.'}
            </div>
        </div>
        '''
        return mark_safe(html)
    policy_summary_panel.short_description = 'Policy Summary'
    
    # Actions
    def activate_policies(self, request, queryset):
        """Activate selected policies"""
        updated = queryset.update(is_active=True)
        self.message_user(request, f'{updated} policy(ies) were successfully activated.')
    activate_policies.short_description = 'Activate selected policies'
    
    def deactivate_policies(self, request, queryset):
        """Deactivate selected policies"""
        updated = queryset.update(is_active=False)
        self.message_user(request, f'{updated} policy(ies) were successfully deactivated.')
    deactivate_policies.short_description = 'Deactivate selected policies'
    
    def set_strictness_required(self, request, queryset):
        """Set strictness to REQUIRED for selected policies"""
        # Check if at least one entity type is allowed
        invalid = queryset.filter(
            allow_supplier=False,
            allow_customer=False,
            allow_employee=False,
            allow_project=False,
            allow_equipment=False
        )
        if invalid.exists():
            self.message_user(
                request,
                f'{invalid.count()} policy(ies) have no allowed entity types and cannot be set to REQUIRED.',
                level='error'
            )
            queryset = queryset.exclude(pk__in=invalid.values_list('pk', flat=True))
        
        updated = queryset.update(strictness=SubLedgerStrictness.REQUIRED)
        self.message_user(request, f'{updated} policy(ies) were set to REQUIRED.')
    set_strictness_required.short_description = 'Set strictness to REQUIRED'
    
    def set_strictness_optional(self, request, queryset):
        """Set strictness to OPTIONAL for selected policies"""
        updated = queryset.update(strictness=SubLedgerStrictness.OPTIONAL)
        self.message_user(request, f'{updated} policy(ies) were set to OPTIONAL.')
    set_strictness_optional.short_description = 'Set strictness to OPTIONAL'
    
    def export_as_csv(self, request, queryset):
        """Export selected policies as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=subledger_policies_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.csv'
        
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Company', 'Account Code', 'Account Name', 'Account Type',
            'Strictness', 'Allow Supplier', 'Allow Customer', 'Allow Employee',
            'Allow Project', 'Allow Equipment', 'Is Active'
        ])
        
        for obj in queryset.select_related('company', 'account'):
            writer.writerow([
                str(obj.id),
                obj.company.company_name if obj.company else '',
                obj.account.code if obj.account else '',
                obj.account.name if obj.account else '',
                obj.account.get_account_type_display() if obj.account else '',
                obj.get_strictness_display(),
                'Yes' if obj.allow_supplier else 'No',
                'Yes' if obj.allow_customer else 'No',
                'Yes' if obj.allow_employee else 'No',
                'Yes' if obj.allow_project else 'No',
                'Yes' if obj.allow_equipment else 'No',
                'Yes' if obj.is_active else 'No',
            ])
        
        return response
    export_as_csv.short_description = 'Export selected as CSV'