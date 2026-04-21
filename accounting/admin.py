from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.db.models import Count
from django.utils.safestring import mark_safe
from django.contrib import admin
from django.utils.html import format_html
from django.db.models import Count,Sum
from django.db.models.functions import Coalesce
from django.urls import reverse
from django.utils.safestring import mark_safe
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from accounting.accounts.utility_funcs.account_funcs import AccountUtils
from django.utils.timezone import localtime, now
from system_manager.signatory_layer.models import ERPSignatoryApproval
from .models import *

from decimal import Decimal
import csv
from io import BytesIO

# For PDF export
try:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter, A4, landscape
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False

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
    list_display = ['id','start_date', 'end_date','company__company_name', 'is_active', 'is_closed']
    search_fields = ['start_date', 'end_date']
    list_filter = ['company']
    
    fieldsets = (
        ('Fiscal Year Details', {
            'fields': ('company','start_date', 'end_date','is_active', 'is_closed')
        }),
    )
@admin.register(FiscalPeriod)
class FiscalYPeriodAdmin(admin.ModelAdmin):
    list_display=['id','fiscal_year','name','start_date','end_date','status']
    search_fields=['name','fiscal_year','start_date','end_date','status']
    list_filter=['fiscal_year']
    ordering=['-start_date']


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
    """Admin interface for Company Accounting Configuration"""
    
    list_display = [
        'company_name', 'coa_type_badge', 'coa_entity_type_badge',
        'code_format', 'spacing_strategy', 'sync_depth',
        'max_hierarchy_depth', 'currency_display',
        'multi_currency_badge', 'updated_at'
    ]
    
    list_filter = [
        'coa_type',
        'coa_entity_type',
        'code_format',
        'spacing_strategy',
        'enable_multi_currency',
        'allow_transactions_on_header',
        'enforce_parent_type_match',
    ]
    
    search_fields = [
        'company__company_name',
        'industry_template'
    ]
    
    readonly_fields = [
        'created_at', 'updated_at',
        'account_statistics',
        'configuration_summary'
    ]
    
    actions = ['export_as_csv', 'export_as_json', 'export_as_pdf']
    
    fieldsets = (
        ('Company Information', {
            'fields': ('company',)
        }),
        ('COA Configuration', {
            'fields': (
                'coa_type',
                'coa_entity_type',
                'sync_depth',
            ),
            'description': 'Configure single or multiple Chart of Accounts setup'
        }),
        ('Code Generation Settings', {
            'fields': (
                'code_format',
                'spacing_strategy',
                'max_hierarchy_depth',
            )
        }),
        ('Account Rules', {
            'fields': (
                'allow_transactions_on_header',
                'enforce_parent_type_match',
            )
        }),
        ('Fiscal Year Settings', {
            'fields': (
                'fiscal_year_start_month',
                'fiscal_year_start_day',
            )
        }),
        ('Currency Settings', {
            'fields': (
                'currency',
                'enable_multi_currency',
            )
        }),
        ('Template & Other Settings', {
            'fields': ('industry_template',),
            'classes': ('collapse',)
        }),
        ('Statistics & Information', {
            'fields': (
                'account_statistics',
                'configuration_summary',
                'created_at',
                'updated_at'
            ),
            'classes': ('collapse',)
        }),
    )
    
    def company_name(self, obj):
        """Display company name with link"""
        return format_html(
            '<strong>{}</strong>',
            obj.company.company_name if obj.company else '-'
        )
    company_name.short_description = 'Company'
    company_name.admin_order_field = 'company__company_name'
    
    def coa_type_badge(self, obj):
        """Display COA type with colored badge"""
        colors_map = {
            'SINGLE': '#28a745',
            'MULTIPLE': '#007bff',
        }
        color = colors_map.get(obj.coa_type, '#6c757d')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px; font-weight: bold;">{}</span>',
            color,
            obj.get_coa_type_display()
        )
    coa_type_badge.short_description = 'COA Type'
    coa_type_badge.admin_order_field = 'coa_type'
    
    def coa_entity_type_badge(self, obj):
        """Display COA entity type with badge"""
        if not obj.coa_entity_type:
            return format_html('<span style="color: #6c757d;">-</span>')
        
        colors_map = {
            'LOCATION': '#17a2b8',
            'SISTER_CONCERN': '#fd7e14',
            'PROJECT': '#6610f2',
            'DEPARTMENT': '#e83e8c',
            'COST_CENTER': '#20c997',
        }
        color = colors_map.get(obj.coa_entity_type, '#6c757d')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 10px; '
            'border-radius: 3px;">{}</span>',
            color,
            obj.get_coa_entity_type_display()
        )
    coa_entity_type_badge.short_description = 'Entity Type'
    coa_entity_type_badge.admin_order_field = 'coa_entity_type'
    
    def currency_display(self, obj):
        """Display currency information"""
        if obj.currency:
            return format_html(
                '{} ({})',
                obj.currency.code,
                obj.currency.symbol
            )
        return '-'
    currency_display.short_description = 'Currency'
    
    def multi_currency_badge(self, obj):
        """Display multi-currency status"""
        if obj.enable_multi_currency:
            return format_html(
                '<span style="color: #28a745;">✓ Enabled</span>'
            )
        return format_html(
            '<span style="color: #dc3545;">✗ Disabled</span>'
        )
    multi_currency_badge.short_description = 'Multi-Currency'
    multi_currency_badge.admin_order_field = 'enable_multi_currency'
    
    def account_statistics(self, obj):
        """Display account statistics for this company"""
        accounts = Account.objects.filter(company=obj.company)
        
        total = accounts.count()
        active = accounts.filter(is_active=True).count()
        inactive = accounts.filter(is_active=False).count()
        headers = accounts.filter(is_header=True).count()
        mother_coa = accounts.filter(
            coa_entity_type='',
            coa_entity_id=''
        ).count()
        
        # Count by account type
        type_counts = {}
        for acc_type, acc_type_display in Account.ACCOUNT_TYPES:
            count = accounts.filter(account_type=acc_type).count()
            type_counts[acc_type_display] = count
        
        # Count by COA entity
        entity_counts = accounts.values('coa_entity_type', 'coa_entity_name').annotate(
            count=Count('id')
        ).order_by('-count')[:5]
        
        html = f'''
        <div style="background: #f8f9fa; padding: 15px; border-radius: 5px;">
            <h3 style="margin-top: 0;">Account Statistics</h3>
            
            <div style="display: grid; grid-template-columns: repeat(2, 1fr); gap: 10px; margin-bottom: 15px;">
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Total Accounts:</strong> {total}
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Mother COA Accounts:</strong> {mother_coa}
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Active:</strong> <span style="color: #28a745;">{active}</span>
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Inactive:</strong> <span style="color: #dc3545;">{inactive}</span>
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Header Accounts:</strong> {headers}
                </div>
                <div style="background: white; padding: 10px; border-radius: 3px;">
                    <strong>Detail Accounts:</strong> {total - headers}
                </div>
            </div>
            
            <h4>By Account Type:</h4>
            <div style="background: white; padding: 10px; border-radius: 3px; margin-bottom: 15px;">
        '''
        
        for type_name, count in type_counts.items():
            percentage = (count / total * 100) if total > 0 else 0
            html += f'''
                <div style="margin: 5px 0;">
                    <strong>{type_name}:</strong> {count} 
                    <span style="color: #6c757d;">({percentage:.1f}%)</span>
                </div>
            '''
        
        html += '</div>'
        
        if entity_counts:
            html += '''
                <h4>Top COA Entities:</h4>
                <div style="background: white; padding: 10px; border-radius: 3px;">
            '''
            for entity in entity_counts:
                entity_type = entity['coa_entity_type'] or 'Mother COA'
                entity_name = entity['coa_entity_name'] or 'Main'
                count = entity['count']
                html += f'''
                    <div style="margin: 5px 0;">
                        <strong>{entity_type} - {entity_name}:</strong> {count} accounts
                    </div>
                '''
            html += '</div>'
        
        html += '</div>'
        return mark_safe(html)
    account_statistics.short_description = 'Account Statistics'
    
    def configuration_summary(self, obj):
        """Display configuration summary"""
        html = f'''
        <div style="background: #e7f3ff; padding: 15px; border-radius: 5px; border-left: 4px solid #007bff;">
            <h3 style="margin-top: 0; color: #007bff;">Configuration Summary</h3>
            
            <table style="width: 100%; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">COA Setup:</td>
                    <td style="padding: 8px;">{obj.get_coa_type_display()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Entity Type:</td>
                    <td style="padding: 8px;">{obj.get_coa_entity_type_display() if obj.coa_entity_type else '-'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Sync Depth:</td>
                    <td style="padding: 8px;">{obj.sync_depth} levels</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Code Format:</td>
                    <td style="padding: 8px;">{obj.get_code_format_display()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Spacing Strategy:</td>
                    <td style="padding: 8px;">{obj.get_spacing_strategy_display()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Max Depth:</td>
                    <td style="padding: 8px;">{obj.max_hierarchy_depth} levels</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Header Transactions:</td>
                    <td style="padding: 8px;">{'Allowed' if obj.allow_transactions_on_header else 'Not Allowed'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Parent Type Match:</td>
                    <td style="padding: 8px;">{'Enforced' if obj.enforce_parent_type_match else 'Not Enforced'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Fiscal Year Start:</td>
                    <td style="padding: 8px;">{obj.fiscal_year_start_month}/{obj.fiscal_year_start_day}</td>
                </tr>
            </table>
        </div>
        '''
        return mark_safe(html)
    configuration_summary.short_description = 'Configuration Summary'
    
    def export_as_csv(self, request, queryset):
        """Export selected configurations as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=accounting_configs_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.csv'
        
        writer = csv.writer(response)
        writer.writerow([
            'Company', 'COA Type', 'COA Entity Type', 'Sync Depth',
            'Code Format', 'Spacing Strategy', 'Max Hierarchy Depth',
            'Allow Transactions on Header', 'Enforce Parent Type Match',
            'Fiscal Year Start', 'Currency', 'Multi-Currency Enabled',
            'Industry Template', 'Created At', 'Updated At'
        ])
        
        for obj in queryset:
            row = [
                obj.company.company_name if obj.company else '',
                obj.get_coa_type_display(),
                obj.get_coa_entity_type_display() if obj.coa_entity_type else '',
                obj.sync_depth,
                obj.get_code_format_display(),
                obj.get_spacing_strategy_display(),
                obj.max_hierarchy_depth,
                'Yes' if obj.allow_transactions_on_header else 'No',
                'Yes' if obj.enforce_parent_type_match else 'No',
                f"{obj.fiscal_year_start_month}/{obj.fiscal_year_start_day}",
                obj.currency.code if obj.currency else '',
                'Yes' if obj.enable_multi_currency else 'No',
                obj.industry_template,
                obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else '',
                obj.updated_at.strftime('%Y-%m-%d %H:%M:%S') if obj.updated_at else ''
            ]
            writer.writerow(row)
        
        return response
    export_as_csv.short_description = "Export selected as CSV"
    
    def export_as_json(self, request, queryset):
        """Export selected configurations as JSON"""
        data = []
        for obj in queryset:
            data.append({
                'company': obj.company.company_name if obj.company else None,
                'company_id': str(obj.company.id) if obj.company else None,
                'coa_type': obj.coa_type,
                'coa_type_display': obj.get_coa_type_display(),
                'coa_entity_type': obj.coa_entity_type,
                'coa_entity_type_display': obj.get_coa_entity_type_display() if obj.coa_entity_type else None,
                'sync_depth': obj.sync_depth,
                'code_format': obj.code_format,
                'code_format_display': obj.get_code_format_display(),
                'spacing_strategy': obj.spacing_strategy,
                'spacing_strategy_display': obj.get_spacing_strategy_display(),
                'max_hierarchy_depth': obj.max_hierarchy_depth,
                'allow_transactions_on_header': obj.allow_transactions_on_header,
                'enforce_parent_type_match': obj.enforce_parent_type_match,
                'fiscal_year_start_month': obj.fiscal_year_start_month,
                'fiscal_year_start_day': obj.fiscal_year_start_day,
                'currency': obj.currency.code if obj.currency else None,
                'enable_multi_currency': obj.enable_multi_currency,
                'industry_template': obj.industry_template,
                'created_at': obj.created_at.isoformat() if obj.created_at else None,
                'updated_at': obj.updated_at.isoformat() if obj.updated_at else None,
            })
        
        response = JsonResponse(data, safe=False, json_dumps_params={'indent': 2})
        response['Content-Disposition'] = f'attachment; filename=accounting_configs_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.json'
        
        return response
    export_as_json.short_description = "Export selected as JSON"
    
    def export_as_pdf(self, request, queryset):
        """Export selected configurations as PDF"""
        if not REPORTLAB_AVAILABLE:
            self.message_user(request, "ReportLab is not installed. Please install it to export PDF.", level='error')
            return
        
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename=accounting_configs_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
        
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(A4))
        elements = []
        
        # Styles
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=20,
            textColor=colors.HexColor('#1f497d'),
            spaceAfter=30,
            alignment=TA_CENTER
        )
        
        # Title
        elements.append(Paragraph("Accounting Configurations", title_style))
        elements.append(Spacer(1, 12))
        
        # Table data
        data = [[
            'Company', 'COA Type', 'Entity Type', 'Sync Depth',
            'Code Format', 'Max Depth', 'Currency'
        ]]
        
        for obj in queryset:
            data.append([
                Paragraph(obj.company.company_name if obj.company else '-', styles['Normal']),
                obj.get_coa_type_display(),
                obj.get_coa_entity_type_display() if obj.coa_entity_type else '-',
                str(obj.sync_depth),
                obj.get_code_format_display(),
                str(obj.max_hierarchy_depth),
                obj.currency.code if obj.currency else '-'
            ])
        
        # Create table
        table = Table(data, repeatRows=1)
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f497d')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 1, colors.black),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        
        elements.append(table)
        
        # Build PDF
        doc.build(elements)
        pdf = buffer.getvalue()
        buffer.close()
        response.write(pdf)
        
        return response
    export_as_pdf.short_description = "Export selected as PDF"


@admin.register(Account)
class AccountAdmin(admin.ModelAdmin):
    """Admin interface for Account model with comprehensive visualization"""

    change_list_template = 'admin/accounting/account_changelist.html'

    list_display = ['id',
        'code_display', 'name_with_hierarchy', 'account_type_badge',
        'coa_identifier_badge', 'parent_display', 'level_indicator',
        'status_badge', 'header_badge', 'synced_badge',
        'normal_balance_badge'
    ]

    list_filter = [
        'account_type',
        'is_active',
        'is_header',
        'is_synced_from_mother',
        'coa_entity_type',
        'company',
        'normal_balance',
    ]

    search_fields = [
        'code', 'name', 'description',
        'company__company_name',
        'coa_entity_name',
        'reference_id'
    ]

    readonly_fields = [
        'id', 'code', 'created_at', 'updated_at',
        'hierarchy_visualization',
        'account_details_panel',
        'children_accounts_panel',
        'audit_trail_panel',
        'full_path_display'
    ]

    autocomplete_fields = ['parent', 'mother_account']

    actions = [
        'activate_accounts', 'deactivate_accounts',
        'export_as_csv', 'export_as_json', 'export_as_pdf',
        'export_coa_tree_csv', 'export_coa_tree_pdf'
    ]

    # ------------------------------------------------------------------
    # Custom URLs: tree view page + JSON data API
    # ------------------------------------------------------------------
    def get_urls(self):
        from django.urls import path
        urls = super().get_urls()
        custom = [
            path(
                'tree-view/',
                self.admin_site.admin_view(self._tree_view),
                name='accounting_account_tree_view',
            ),
            path(
                'tree-data/',
                self.admin_site.admin_view(self._tree_data_api),
                name='accounting_account_tree_data',
            ),
        ]
        return custom + urls

    def _tree_view(self, request):
        """Render the interactive COA tree view page."""
        from snapshot.models import CompanyModelSnapShot
        companies = CompanyModelSnapShot.objects.all().order_by('company_name')
        context = {
            **self.admin_site.each_context(request),
            'title': 'Chart of Accounts – Tree View',
            'opts': self.model._meta,
            'app_label': self.model._meta.app_label,
            'companies': companies,
            'account_types': Account.ACCOUNT_TYPES,
        }
        return render(request, 'admin/accounting/account_tree_view.html', context)

    def _tree_data_api(self, request):
        """
        Return the full COA tree as JSON for the given company.

        Query params:
          company_id  – required UUID
          types       – comma-separated account_type values  (optional, default all)
          active      – 'true' | 'false' | '' (default: all)
          entity_type – coa_entity_type value  (optional)
        """
        company_id = request.GET.get('company_id', '').strip()
        if not company_id:
            return JsonResponse({'error': 'company_id is required'}, status=400)

        qs = Account.objects.filter(company_id=company_id).select_related('parent')

        # Optional filters
        types = [t for t in request.GET.get('types', '').split(',') if t]
        if types:
            qs = qs.filter(account_type__in=types)

        active_param = request.GET.get('active', '').strip().lower()
        if active_param == 'true':
            qs = qs.filter(is_active=True)
        elif active_param == 'false':
            qs = qs.filter(is_active=False)

        entity_type = request.GET.get('entity_type', '').strip()
        if entity_type:
            qs = qs.filter(coa_entity_type=entity_type)

        # Build flat lookup then assemble tree
        accounts_by_id = {}
        children_map = {}   # parent_id → [child_id, ...]

        for acc in qs.order_by('code'):
            edit_url = reverse('admin:accounting_account_change', args=[acc.pk])
            accounts_by_id[acc.pk] = {
                'id': acc.pk,
                'code': acc.code,
                'name': acc.name,
                'account_type': acc.account_type,
                'account_type_display': acc.get_account_type_display(),
                'normal_balance': acc.normal_balance,
                'is_header': acc.is_header,
                'is_active': acc.is_active,
                'coa_entity_type': acc.coa_entity_type or '',
                'coa_entity_name': acc.coa_entity_name or '',
                'reference_id': acc.reference_id or '',
                'description': acc.description or '',
                'parent_id': acc.parent_id,
                'edit_url': edit_url,
                'children': [],
            }
            parent_id = acc.parent_id
            children_map.setdefault(parent_id, []).append(acc.pk)

        # Wire up children lists
        for parent_id, child_ids in children_map.items():
            if parent_id and parent_id in accounts_by_id:
                accounts_by_id[parent_id]['children'] = child_ids

        # Collect root nodes (parent is None OR parent was filtered out)
        roots = [
            acc for acc in accounts_by_id.values()
            if acc['parent_id'] is None or acc['parent_id'] not in accounts_by_id
        ]
        roots.sort(key=lambda a: a['code'])

        def build_node(acc_data):
            """Recursively convert child_id list to nested dicts."""
            node = {k: v for k, v in acc_data.items() if k != 'children'}
            node['children'] = [
                build_node(accounts_by_id[cid])
                for cid in sorted(acc_data['children'], key=lambda x: accounts_by_id[x]['code'])
                if cid in accounts_by_id
            ]
            return node

        tree = [build_node(r) for r in roots]
        return JsonResponse({'tree': tree}, safe=False)
    
    fieldsets = (
        ('Account Information', {
            'fields': (
                'company',
                'code',
                'name',
                'account_type',
                'normal_balance',
                'description',
            )
        }),
        ('Hierarchy', {
            'fields': (
                'parent',
                'is_header',
                'full_path_display',
            )
        }),
        ('COA Configuration', {
            'fields': (
                'coa_entity_type',
                'coa_entity_content_type',
                'coa_entity_id',
                'coa_entity_name',
                'reference_id',
            ),
            'classes': ('collapse',)
        }),
        ('Mother COA Sync', {
            'fields': (
                'mother_account',
                'is_synced_from_mother',
            ),
            'classes': ('collapse',)
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Visualizations', {
            'fields': (
                'hierarchy_visualization',
                'account_details_panel',
                'children_accounts_panel',
            ),
            'classes': ('collapse',)
        }),
        ('Audit Information', {
            'fields': (
                'audit_trail_panel',
                'created_at',
                'updated_at',
            ),
            'classes': ('collapse',)
        }),
    )
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        qs = qs.select_related(
            'company', 'parent', 'mother_account',
            'coa_entity_content_type'
        ).prefetch_related('children')
        
        # Don't apply hierarchical ordering if search/filter is active
        if request.GET.get('q') or any(key for key in request.GET if key.startswith('account_type') or key.startswith('is_')):
            return qs.order_by('code')
        
        # Build tree using AccountUtils
        account_utils = AccountUtils(request)
        tree = account_utils._build_detailed_tree(qs)
        
        # Flatten tree to maintain hierarchical order
        ordered_ids = []
        
        def flatten_tree(nodes):
            """Recursively flatten tree nodes maintaining parent-child order"""
            for node in sorted(nodes, key=lambda x: x['code']):  # Sort siblings by code
                ordered_ids.append(node['id'])
                if node.get('children'):
                    flatten_tree(node['children'])
        
        flatten_tree(tree)
        
        # Preserve the hierarchical order
        if ordered_ids:
            table_name = Account._meta.db_table
            preserved_order = 'CASE '
            for index, pk in enumerate(ordered_ids):
                preserved_order += f'WHEN {table_name}.id={pk} THEN {index} '
            preserved_order += 'END'
            
            return qs.extra(select={'ordering': preserved_order}, order_by=['ordering'])
        
        return qs.order_by('code')

        
    
    def code_display(self, obj):
        """Display account code with styling"""
        return format_html(
            '<code style="background: #5f5fd9; padding: 2px 6px; '
            'border-radius: 3px; font-weight: bold;">{}</code>',
            obj.code
        )
    code_display.short_description = 'Code'
    code_display.admin_order_field = 'code'
    
    def name_with_hierarchy(self, obj):
        """Display name with indentation based on hierarchy level"""
        level = obj.get_level()
        indent = '&nbsp;&nbsp;&nbsp;&nbsp;' * level
        icon = '📁' if obj.is_header else '📄'
        
        return format_html(
            '{}{} <strong>{}</strong>',
            mark_safe(indent),
            icon,
            obj.name
        )
    name_with_hierarchy.short_description = 'Account Name'
    name_with_hierarchy.admin_order_field = 'name'
    
    def account_type_badge(self, obj):
        """Display account type with colored badge"""
        colors_map = {
            'ASSET': '#28a745',
            'LIABILITY': '#dc3545',
            'EQUITY': '#6610f2',
            'REVENUE': '#007bff',
            'EXPENSE': '#fd7e14',
        }
        color = colors_map.get(obj.account_type, '#6c757d')
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px; font-weight: bold;">{}</span>',
            color,
            obj.get_account_type_display()
        )
    account_type_badge.short_description = 'Type'
    account_type_badge.admin_order_field = 'account_type'
    
    def coa_identifier_badge(self, obj):
        """Display COA identifier"""
        if obj.is_mother_coa():
            return format_html(
                '<span style="background-color: #6610f2; color: white; padding: 3px 8px; '
                'border-radius: 3px; font-size: 11px;">🏢 Mother COA</span>'
            )
        
        colors_map = {
            'LOCATION': '#17a2b8',
            'SISTER_CONCERN': '#fd7e14',
            'PROJECT': '#6610f2',
            'DEPARTMENT': '#e83e8c',
            'COST_CENTER': '#20c997',
        }
        color = colors_map.get(obj.coa_entity_type, '#6c757d')
        
        return format_html(
            '<span style="background-color: {}; color: white; padding: 3px 8px; '
            'border-radius: 3px; font-size: 11px;">{} {}</span>',
            color,
            obj.reference_id,
            obj.coa_entity_name or obj.coa_entity_type
        )
    coa_identifier_badge.short_description = 'COA'
    
    def parent_display(self, obj):
        """Display parent account with link"""
        if obj.parent:
            url = reverse('admin:accounting_account_change', args=[obj.parent.pk])
            return format_html(
                '<a href="{}">{}</a>',
                url,
                f"{obj.parent.code} - {obj.parent.name}"
            )
        return format_html('<span style="color: #6c757d;">Root</span>')
    parent_display.short_description = 'Parent'
    
    def level_indicator(self, obj):
        """Display hierarchy level"""
        level = obj.get_level()
        bars = '▓' * (level + 1)
        return format_html(
            '<span style="color: #007bff;" title="Level {}">{}  L{}</span>',
            level,
            bars,
            level
        )
    level_indicator.short_description = 'Level'
    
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
    
    def header_badge(self, obj):
        """Display header account indicator"""
        if obj.is_header:
            return format_html(
                '<span style="background-color: #6c757d; color: white; padding: 2px 6px; '
                'border-radius: 3px; font-size: 10px;">HEADER</span>'
            )
        return format_html('<span style="color: #6c757d;">-</span>')
    header_badge.short_description = 'Header'
    header_badge.admin_order_field = 'is_header'
    
    def synced_badge(self, obj):
        """Display sync status"""
        if obj.is_synced_from_mother:
            return format_html(
                '<span style="color: #007bff;" title="Synced from mother COA">🔄 Synced</span>'
            )
        return format_html('<span style="color: #6c757d;">-</span>')
    synced_badge.short_description = 'Sync'
    synced_badge.admin_order_field = 'is_synced_from_mother'
    
    def normal_balance_badge(self, obj):
        """Display normal balance"""
        if obj.normal_balance == 'DEBIT':
            return format_html(
                '<span style="color: #28a745; font-weight: bold;">DR</span>'
            )
        elif obj.normal_balance == 'CREDIT':
            return format_html(
                '<span style="color: #dc3545; font-weight: bold;">CR</span>'
            )
        return format_html('<span style="color: #6c757d;">-</span>')
    normal_balance_badge.short_description = 'Debit/Credit'
    normal_balance_badge.admin_order_field = 'normal_balance'
    
    def full_path_display(self, obj):
        """Display full hierarchical path"""
        return format_html(
            '<div style="background: #f8f9fa; padding: 10px; border-radius: 3px; '
            'font-family: monospace;">{}</div>',
            obj.get_full_path()
        )
    full_path_display.short_description = 'Full Path'
    
    def hierarchy_visualization(self, obj):
        """Display hierarchy tree visualization"""
        html = '<div style="background: #f8f9fa; padding: 15px; border-radius: 5px;">'
        html += '<h3 style="margin-top: 0;">Hierarchy Visualization</h3>'
        
        # Show ancestors
        ancestors = []
        current = obj.parent
        while current:
            ancestors.insert(0, current)
            current = current.parent
        
        if ancestors:
            html += '<h4>Ancestors:</h4><div style="background: white; padding: 10px; border-radius: 3px; margin-bottom: 10px;">'
            for i, ancestor in enumerate(ancestors):
                indent = '&nbsp;&nbsp;' * i
                url = reverse('admin:accounting_account_change', args=[ancestor.pk])
                html += f'{indent}↳ <a href="{url}">{ancestor.code} - {ancestor.name}</a><br/>'
            html += '</div>'
        
        # Show current account
        html += '<div style="background: #007bff; color: white; padding: 10px; border-radius: 3px; margin: 10px 0;">'
        html += f'<strong>Current: {obj.code} - {obj.name}</strong> (Level {obj.get_level()})'
        html += '</div>'
        
        # Show children
        children = obj.children.all()
        if children:
            html += f'<h4>Children ({children.count()}):</h4>'
            html += '<div style="background: white; padding: 10px; border-radius: 3px;">'
            for child in children:
                url = reverse('admin:accounting_account_change', args=[child.pk])
                icon = '📁' if child.is_header else '📄'
                html += f'{icon} <a href="{url}">{child.code} - {child.name}</a><br/>'
            html += '</div>'
        
        html += '</div>'
        return mark_safe(html)
    hierarchy_visualization.short_description = 'Hierarchy'
    
    def account_details_panel(self, obj):
        """Display detailed account information panel"""
        config = obj.get_config()
        can_delete, delete_message = obj.can_be_deleted()
        
        html = f'''
        <div style="background: #fff3cd; padding: 15px; border-radius: 5px; border-left: 4px solid #ffc107;">
            <h3 style="margin-top: 0; color: #856404;">Account Details</h3>
            
            <table style="width: 100%; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold; width: 30%;">Company:</td>
                    <td style="padding: 8px;">{obj.company.company_name}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Account Code:</td>
                    <td style="padding: 8px;"><code>{obj.code}</code></td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Full Path:</td>
                    <td style="padding: 8px;">{obj.get_full_path()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Hierarchy Level:</td>
                    <td style="padding: 8px;">Level {obj.get_level()}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Has Children:</td>
                    <td style="padding: 8px;">{'Yes' if obj.has_children else 'No'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Can Be Deleted:</td>
                    <td style="padding: 8px;">
                        {'<span style="color: #28a745;">Yes</span>' if can_delete else f'<span style="color: #dc3545;">No</span> - {delete_message}'}
                    </td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">COA Type:</td>
                    <td style="padding: 8px;">{config.get_coa_type_display()}</td>
                </tr>
        '''
        
        if obj.mother_account:
            html += f'''
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Mother Account:</td>
                    <td style="padding: 8px;">
                        <a href="{reverse('admin:accounting_account_change', args=[obj.mother_account.pk])}">
                            {obj.mother_account.code} - {obj.mother_account.name}
                        </a>
                    </td>
                </tr>
            '''
        
        html += '''
            </table>
        </div>
        '''
        return mark_safe(html)
    account_details_panel.short_description = 'Details'
    
    def children_accounts_panel(self, obj):
        """Display children accounts panel"""
        children = obj.children.all().order_by('code')
        descendants = obj.get_descendants()
        
        html = f'''
        <div style="background: #d1ecf1; padding: 15px; border-radius: 5px; border-left: 4px solid #17a2b8;">
            <h3 style="margin-top: 0; color: #0c5460;">Child Accounts</h3>
            
            <div style="margin-bottom: 15px;">
                <strong>Direct Children:</strong> {children.count()} | 
                <strong>Total Descendants:</strong> {len(descendants)}
            </div>
        '''
        
        if children:
            html += '<table style="width: 100%; background: white; border-collapse: collapse;">'
            html += '''
                <thead>
                    <tr style="background: #17a2b8; color: white;">
                        <th style="padding: 8px; text-align: left;">Code</th>
                        <th style="padding: 8px; text-align: left;">Name</th>
                        <th style="padding: 8px; text-align: left;">Type</th>
                        <th style="padding: 8px; text-align: center;">Header</th>
                        <th style="padding: 8px; text-align: center;">Active</th>
                    </tr>
                </thead>
                <tbody>
            '''
            
            for child in children:
                url = reverse('admin:accounting_account_change', args=[child.pk])
                status_color = '#28a745' if child.is_active else '#dc3545'
                html += f'''
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 8px;"><a href="{url}"><code>{child.code}</code></a></td>
                        <td style="padding: 8px;">{child.name}</td>
                        <td style="padding: 8px;">{child.get_account_type_display()}</td>
                        <td style="padding: 8px; text-align: center;">{'✓' if child.is_header else '-'}</td>
                        <td style="padding: 8px; text-align: center;">
                            <span style="color: {status_color};">●</span>
                        </td>
                    </tr>
                '''
            
            html += '</tbody></table>'
        else:
            html += '<p style="color: #6c757d; font-style: italic;">No child accounts</p>'
        
        html += '</div>'
        return mark_safe(html)
    children_accounts_panel.short_description = 'Children'
    
    def audit_trail_panel(self, obj):
        """Display audit trail information"""
        html = f'''
        <div style="background: #f8d7da; padding: 15px; border-radius: 5px; border-left: 4px solid #dc3545;">
            <h3 style="margin-top: 0; color: #721c24;">Audit Trail</h3>
            
            <table style="width: 100%; border-collapse: collapse;">
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold; width: 30%;">Created By:</td>
                    <td style="padding: 8px;">
                        {obj.created_by_user_display_name or '-'} 
                        <span style="color: #6c757d;">({obj.get_created_by_user_type_display()})</span>
                    </td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Created At:</td>
                    <td style="padding: 8px;">{obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else '-'}</td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Updated By:</td>
                    <td style="padding: 8px;">
                        {obj.updated_by_user_display_name or '-'}
                        <span style="color: #6c757d;">({obj.get_updated_by_user_type_display()})</span>
                    </td>
                </tr>
                <tr style="border-bottom: 1px solid #dee2e6;">
                    <td style="padding: 8px; font-weight: bold;">Updated At:</td>
                    <td style="padding: 8px;">{obj.updated_at.strftime('%Y-%m-%d %H:%M:%S') if obj.updated_at else '-'}</td>
                </tr>
            </table>
        </div>
        '''
        return mark_safe(html)
    audit_trail_panel.short_description = 'Audit Trail'
    
    # Custom actions
    def activate_accounts(self, request, queryset):
        """Activate selected accounts"""
        updated = queryset.update(is_active=True)
        self.message_user(
            request,
            f'{updated} account(s) were successfully activated.'
        )
    activate_accounts.short_description = 'Activate selected accounts'
    
    def deactivate_accounts(self, request, queryset):
        """Deactivate selected accounts"""
        updated = queryset.update(is_active=False)
        self.message_user(
            request,
            f'{updated} account(s) were successfully deactivated.'
        )
    deactivate_accounts.short_description = 'Deactivate selected accounts'
    
    def export_as_csv(self, request, queryset):
        """Export selected accounts as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=accounts_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.csv'
        
        writer = csv.writer(response)
        writer.writerow([
            'Code', 'Name', 'Account Type', 'Normal Balance', 'Parent Code',
            'Parent Name', 'Full Path', 'Level', 'Is Header', 'Is Active',
            'COA Entity Type', 'COA Entity Name', 'Reference ID',
            'Is Mother COA', 'Is Synced', 'Description', 'Company',
            'Created At', 'Updated At'
        ])
        
        for obj in queryset:
            row = [
                obj.code,
                obj.name,
                obj.get_account_type_display(),
                obj.normal_balance,
                obj.parent.code if obj.parent else '',
                obj.parent.name if obj.parent else '',
                obj.get_full_path(),
                obj.get_level(),
                'Yes' if obj.is_header else 'No',
                'Yes' if obj.is_active else 'No',
                obj.coa_entity_type,
                obj.coa_entity_name,
                obj.reference_id,
                'Yes' if obj.is_mother_coa() else 'No',
                'Yes' if obj.is_synced_from_mother else 'No',
                obj.description,
                obj.company.company_name if obj.company else '',
                obj.created_at.strftime('%Y-%m-%d %H:%M:%S') if obj.created_at else '',
                obj.updated_at.strftime('%Y-%m-%d %H:%M:%S') if obj.updated_at else ''
            ]
            writer.writerow(row)
        
        return response
    export_as_csv.short_description = "Export selected as CSV"
    
    def export_as_json(self, request, queryset):
        """Export selected accounts as JSON"""
        data = []
        for obj in queryset:
            data.append({
                'id': obj.id,
                'code': obj.code,
                'name': obj.name,
                'account_type': obj.account_type,
                'account_type_display': obj.get_account_type_display(),
                'normal_balance': obj.normal_balance,
                'parent_code': obj.parent.code if obj.parent else None,
                'parent_name': obj.parent.name if obj.parent else None,
                'full_path': obj.get_full_path(),
                'level': obj.get_level(),
                'is_header': obj.is_header,
                'is_active': obj.is_active,
                'coa_entity_type': obj.coa_entity_type,
                'coa_entity_name': obj.coa_entity_name,
                'reference_id': obj.reference_id,
                'is_mother_coa': obj.is_mother_coa(),
                'is_synced_from_mother': obj.is_synced_from_mother,
                'description': obj.description,
                'company': obj.company.company_name if obj.company else None,
                'company_id': str(obj.company.id) if obj.company else None,
                'created_at': obj.created_at.isoformat() if obj.created_at else None,
                'updated_at': obj.updated_at.isoformat() if obj.updated_at else None,
            })
        
        response = JsonResponse(data, safe=False, json_dumps_params={'indent': 2})
        response['Content-Disposition'] = f'attachment; filename=accounts_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.json'
        
        return response
    export_as_json.short_description = "Export selected as JSON"
    
    def export_as_pdf(self, request, queryset):
        """Export selected accounts as PDF"""
        if not REPORTLAB_AVAILABLE:
            self.message_user(request, "ReportLab is not installed. Please install it to export PDF.", level='error')
            return
        
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename=accounts_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
        
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), topMargin=0.5*inch, bottomMargin=0.5*inch)
        elements = []
        
        # Styles
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=20,
            textColor=colors.HexColor('#1f497d'),
            spaceAfter=20,
            alignment=TA_CENTER
        )
        
        # Title
        elements.append(Paragraph("Chart of Accounts", title_style))
        elements.append(Spacer(1, 12))
        
        # Table data
        data = [[
            'Code', 'Name', 'Type', 'Parent', 'Level',
            'Header', 'Active', 'COA'
        ]]
        
        for obj in queryset:
            data.append([
                obj.code,
                Paragraph(obj.name[:30], styles['Normal']),
                obj.get_account_type_display()[:3],
                obj.parent.code if obj.parent else '-',
                str(obj.get_level()),
                'Y' if obj.is_header else 'N',
                'Y' if obj.is_active else 'N',
                obj.reference_id or 'Mother'
            ])
        
        # Create table
        table = Table(data, repeatRows=1, colWidths=[1*inch, 2.5*inch, 0.7*inch, 1*inch, 0.6*inch, 0.6*inch, 0.6*inch, 1*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f497d')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 7),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        
        elements.append(table)
        
        # Build PDF
        doc.build(elements)
        pdf = buffer.getvalue()
        buffer.close()
        response.write(pdf)
        
        return response
    export_as_pdf.short_description = "Export selected as PDF"
    
    def export_coa_tree_csv(self, request, queryset):
        """Export Chart of Accounts tree structure as CSV"""
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename=coa_tree_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.csv'
        
        writer = csv.writer(response)
        writer.writerow([
            'Level', 'Code', 'Name', 'Account Type', 'Normal Balance',
            'Is Header', 'Is Active', 'Full Path', 'COA Entity', 'Reference ID'
        ])
        
        # Get root accounts from queryset
        root_accounts = queryset.filter(parent__isnull=True).order_by('code')
        
        def write_account_tree(account, writer):
            """Recursively write account and its children"""
            level = account.get_level()
            indent = '  ' * level
            
            row = [
                level,
                account.code,
                f"{indent}{account.name}",
                account.get_account_type_display(),
                account.normal_balance,
                'Yes' if account.is_header else 'No',
                'Yes' if account.is_active else 'No',
                account.get_full_path(),
                account.coa_entity_name or 'Mother COA',
                account.reference_id or '-'
            ]
            writer.writerow(row)
            
            # Write children
            for child in account.children.all().order_by('code'):
                write_account_tree(child, writer)
        
        for root_account in root_accounts:
            write_account_tree(root_account, writer)
        
        return response
    export_coa_tree_csv.short_description = "Export COA Tree as CSV"
    
    def export_coa_tree_pdf(self, request, queryset):
        """Export Chart of Accounts tree structure as PDF"""
        if not REPORTLAB_AVAILABLE:
            self.message_user(request, "ReportLab is not installed. Please install it to export PDF.", level='error')
            return
        
        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename=coa_tree_{localtime(now()).strftime("%Y%m%d_%H%M%S")}.pdf'
        
        buffer = BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), topMargin=0.5*inch, bottomMargin=0.5*inch)
        elements = []
        
        # Styles
        styles = getSampleStyleSheet()
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=20,
            textColor=colors.HexColor('#1f497d'),
            spaceAfter=20,
            alignment=TA_CENTER
        )
        
        # Title
        elements.append(Paragraph("Chart of Accounts - Tree Structure", title_style))
        elements.append(Spacer(1, 12))
        
        # Get root accounts from queryset
        root_accounts = queryset.filter(parent__isnull=True).order_by('code')
        
        # Table data
        data = [['Code', 'Account Name (Hierarchical)', 'Type', 'Balance', 'Status']]
        
        def add_account_to_table(account, data):
            """Recursively add account and its children to table"""
            level = account.get_level()
            indent = '  ' * level
            icon = '📁 ' if account.is_header else '📄 '
            
            status = '✓' if account.is_active else '✗'
            
            data.append([
                account.code,
                Paragraph(f"{indent}{icon}{account.name}", styles['Normal']),
                account.get_account_type_display()[:4],
                account.normal_balance[:2] if account.normal_balance else '-',
                status
            ])
            
            # Add children
            for child in account.children.all().order_by('code'):
                add_account_to_table(child, data)
        
        for root_account in root_accounts:
            add_account_to_table(root_account, data)
        
        # Create table
        table = Table(data, repeatRows=1, colWidths=[1.2*inch, 4*inch, 0.8*inch, 0.8*inch, 0.6*inch])
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1f497d')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 9),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 8),
            ('BACKGROUND', (0, 1), (-1, -1), colors.beige),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 7),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.lightgrey]),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ]))
        
        elements.append(table)
        
        # Build PDF
        doc.build(elements)
        pdf = buffer.getvalue()
        buffer.close()
        response.write(pdf)
        
        return response
    export_coa_tree_pdf.short_description = "Export COA Tree as PDF"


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



# -------------------------
# Journal
# -------------------------

class JournalSequenceInline(admin.StackedInline):
    model = JournalSequence
    extra = 0
    can_delete = False
    fk_name = 'journal'
    fields = ('reset', 'current_no', 'last_reset_year')
    readonly_fields = ('current_no', 'last_reset_year')


class JournalLineInline(admin.TabularInline):
    model = JournalLine
    extra = 1
    fields = (
        'line_no',
        'account', 
        'cost_center',
        'subsidiary_entity',
        'description',
        'debit', 'credit',
    )
    raw_id_fields = ('account', 'cost_center','subsidiary_entity')
    readonly_fields = ('subsidiary_entity_type', 'subsidiary_code', 'subsidiary_name')
    ordering = ('line_no',)
    search_fields = ['entry__id']
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('account', 'cost_center', 'subsidiary_entity')

    # Auto-assign incremental line_no if left blank/new
    def save_new(self, form, commit=True):
        obj = super().save_new(form, commit=False)
        if not obj.line_no:
            max_ln = (
                JournalLine.objects
                .filter(entry=obj.entry)
                .aggregate(m=Coalesce(Sum('line_no'), 0))
                .get('m') or 0
            )
            # if they used SUM, better to use max() not sum. Let's use a safe fallback:
        return obj

    def save_formset(self, request, form, formset, change):
        """
        Ensure each added line without line_no gets a proper sequential number.
        """
        if formset.model is not JournalLine:
            return super().save_formset(request, form, formset, change)

        instances = formset.save(commit=False)

        # Determine current max line number for this entry
        # For each unique entry across instances (mostly one entry)
        by_entry = {}
        for inst in instances:
            if inst.entry_id:
                by_entry.setdefault(inst.entry_id, inst)

        for entry_id in by_entry.keys():
            try:
                max_line = (
                    JournalLine.objects
                    .filter(entry_id=entry_id)
                    .aggregate(m=admin.models.Max('line_no'))
                    .get('m') or 0
                )
            except Exception:
                max_line = 0

            # assign numbers for those without line_no
            for inst in [i for i in instances if i.entry_id == entry_id]:
                if not inst.line_no or inst.line_no <= 0:
                    max_line += 1
                    inst.line_no = max_line

        # now save safely
        for obj in instances:
            obj.save()
        formset.save_m2m()

@admin.register(Journal)
class JournalAdmin(admin.ModelAdmin):
    list_display = (
        'id','code', 'name', 'company', 'category', 'required_fields',
        'default_currency', 'allow_manual', 'sequence_prefix',
        'sequence_state',
    )
    list_filter = ('company', 'category', 'allow_manual', 'default_currency')
    search_fields = ('code', 'name', 'company__company_name')
    raw_id_fields = ('company', 'default_currency')
    inlines = [JournalSequenceInline]
    ordering = ('company', 'code')

    def sequence_state(self, obj):
        try:
            seq = obj.sequence
            return f"{seq.reset} | {seq.last_reset_year} | #{seq.current_no}"
        except JournalSequence.DoesNotExist:
            return "No sequence"
    sequence_state.short_description = "Sequence"


@admin.register(JournalSequence)
class JournalSequenceAdmin(admin.ModelAdmin):
    list_display = ('journal', 'reset', 'current_no', 'last_reset_year')
    list_filter = ('reset',)
    search_fields = ('journal__code', 'journal__name')
    raw_id_fields = ('journal',)
    readonly_fields = ('current_no', 'last_reset_year')


class ReadOnlyAfterPostMixin:
    """
    Prevent edits on POSTED/REVERSED entries (and their lines) from admin.
    """
    def get_readonly_fields(self, request, obj=None):
        ro = list(getattr(self, 'readonly_fields', []))
        if obj and getattr(obj, 'status', None) in ('POSTED', 'REVERSED'):
            # make almost everything readonly after posting
            return tuple(set(ro + [
                'company', 'journal', 'date', 'period', 'doc_no', 'status',
                'reference', 'narration', 'currency',
                'external_id', 'reversal_of',
                'coa_entity_type', 'coa_entity_id', 'reference_id',
            ]))
        return tuple(ro)

    def has_delete_permission(self, request, obj=None):
        if obj and getattr(obj, 'status', None) in ('POSTED', 'REVERSED'):
            return False
        return super().has_delete_permission(request, obj=obj)


@admin.register(JournalEntry)
class JournalEntryAdmin(ReadOnlyAfterPostMixin, admin.ModelAdmin):
    list_display = (
        'id','doc_no', 'status',
        'journal', 'company',
        'date', 'period',
        'currency',
        'total_debit', 'total_credit',
        'coa_scope','created_at'
    )
    list_filter = ('company', 'journal', 'status', 'currency', 'period')
    search_fields = (
        'doc_no', 'reference', 'narration',
        'journal__code', 'journal__name',
        'company__company_name'
    )
    raw_id_fields = (
        'company', 'journal', 'period', 'currency',
        'reversal_of',
    )
    inlines = [JournalLineInline]
    ordering = ('-date', '-doc_no')

    readonly_fields = ('doc_no',)

    # Totals for list_display
    def total_debit(self, obj):
        agg = obj.lines.aggregate(d=Coalesce(Sum('debit'), Decimal('0')))
        return f"{agg['d']:.2f}"
    total_debit.short_description = "Debit"

    def total_credit(self, obj):
        agg = obj.lines.aggregate(c=Coalesce(Sum('credit'), Decimal('0')))
        return f"{agg['c']:.2f}"
    total_credit.short_description = "Credit"

    def coa_scope(self, obj):
        if not obj.coa_entity_type and not obj.coa_entity_id:
            return "Mother COA"
        return f"{obj.coa_entity_type or ''}:{obj.coa_entity_id or ''}"
    coa_scope.short_description = "COA Scope"

    # Keep company/journal immutable after creation to avoid cross-company leaks
    def get_readonly_fields(self, request, obj=None):
        ro = list(super().get_readonly_fields(request, obj))
        if obj:  # editing existing
            ro += ['company', 'journal']
        return tuple(set(ro))

    def delete_model(self, request, obj):
        # Delete related approvals
        ERPSignatoryApproval.objects.filter(
            task_object_id=obj.id
        ).delete()
        super().delete_model(request, obj)


    def delete_queryset(self, request, queryset):

        for obj in queryset:
            ERPSignatoryApproval.objects.filter(
                task_object_id=obj.id
            ).delete()

        super().delete_queryset(request, queryset)


@admin.register(JournalLine)
class JournalLineAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'entry_display',
        'line_no',
        'account_display',
        'subsidiary_entity_display',  # Added
        'cost_center',
        'debit', 
        'credit', 
        'description_short',
    )
    list_filter = (
        'entry__company',
        'cost_center', 
        'entry__journal',
        'subsidiary_entity__entity_type',  # Added
        'entry__status',
    )
    search_fields = (
        'entry__doc_no', 
        'description',
        'account__code', 
        'account__name',
        'cost_center__cost_center_name',
        'subsidiary_entity__code',  # Added
        'subsidiary_entity__display_name',  # Added
        'subsidiary_code',
        'subsidiary_name',
    )
    raw_id_fields = ('entry', 'account', 'cost_center', 'subsidiary_entity')
    readonly_fields = (
        'id',
        'subsidiary_entity_type',
        'subsidiary_code', 
        'subsidiary_name',
        'subsidiary_details_panel',
    )
    ordering = ('entry', 'line_no')
    
    fieldsets = (
        ('Journal Entry', {
            'fields': ('entry', 'line_no')
        }),
        ('Account & Analysis', {
            'fields': ('account', 'cost_center', 'description')
        }),
        ('Subsidiary Entity', {
            'fields': (
                'subsidiary_entity',
                'subsidiary_entity_type',
                'subsidiary_code',
                'subsidiary_name',
            ),
            'description': 'Subsidiary ledger tagging (for AP/AR tracking by supplier, customer, etc.)'
        }),
        ('Amounts', {
            'fields': ('debit', 'credit')
        }),
        ('Subsidiary Details', {
            'fields': ('subsidiary_details_panel',),
            'classes': ('collapse',)
        }),
    )

    def entry_display(self, obj):
        """Display entry with link"""
        if obj.entry:
            url = reverse('admin:accounting_journalentry_change', args=[obj.entry.pk])
            status_colors = {
                'DRAFT': '#ffc107',
                'SUBMITTED': '#17a2b8',
                'POSTED': '#28a745',
                'REVERSED': '#dc3545',
            }
            color = status_colors.get(obj.entry.status, '#6c757d')
            return format_html(
                '<a href="{}">{}</a> <span style="color: {};">●</span>',
                url,
                obj.entry.doc_no or str(obj.entry.id)[:8],
                color
            )
        return '-'
    entry_display.short_description = 'Entry'
    entry_display.admin_order_field = 'entry__doc_no'

    def account_display(self, obj):
        """Display account code and name"""
        if obj.account:
            return format_html(
                '<code>{}</code> {}',
                obj.account.code,
                obj.account.name[:20] + '...' if len(obj.account.name) > 20 else obj.account.name
            )
        return '-'
    account_display.short_description = 'Account'
    account_display.admin_order_field = 'account__code'

    def subsidiary_entity_display(self, obj):
        """Display subsidiary entity with type badge"""
        if obj.subsidiary_entity:
            colors_map = {
                'SUPPLIER': '#28a745',
                'CUSTOMER': '#007bff',
                'EMPLOYEE': '#6610f2',
                'PROJECT': '#fd7e14',
                'EQUIPMENT': '#17a2b8',
            }
            entity = obj.subsidiary_entity
            color = colors_map.get(entity.entity_type, '#6c757d')
            
            return format_html(
                '<span style="background-color: {}; color: white; padding: 2px 5px; '
                'border-radius: 3px; font-size: 10px; margin-right: 4px;">{}</span>'
                '<span title="{}">{}</span>',
                color,
                entity.entity_type[:3],
                entity.display_name or entity.code,
                entity.code or str(entity.id)[:8]
            )
        # Show snapshot data if entity was deleted/unlinked
        elif obj.subsidiary_code or obj.subsidiary_name:
            return format_html(
                '<span style="color: #6c757d;" title="Snapshot: {} - {}">'
                '📸 {} ({})</span>',
                obj.subsidiary_entity_type,
                obj.subsidiary_name,
                obj.subsidiary_code or '—',
                obj.subsidiary_entity_type[:3] if obj.subsidiary_entity_type else '—'
            )
        return format_html('<span style="color: #6c757d;">—</span>')
    subsidiary_entity_display.short_description = 'Subsidiary'

    def description_short(self, obj):
        if not obj.description:
            return ''
        return (obj.description[:40] + '…') if len(obj.description) > 40 else obj.description
    description_short.short_description = "Description"

    def subsidiary_details_panel(self, obj):
        """Display subsidiary entity details panel"""
        if not obj.subsidiary_entity and not obj.subsidiary_code:
            return mark_safe('<span style="color: #6c757d;">No subsidiary entity assigned</span>')
        
        if obj.subsidiary_entity:
            entity = obj.subsidiary_entity
            html = f'''
            <div style="background: #e7f3ff; padding: 15px; border-radius: 5px; border-left: 4px solid #007bff;">
                <h4 style="margin-top: 0; color: #0056b3;">Linked Subsidiary Entity</h4>
                <table style="width: 100%; border-collapse: collapse;">
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold; width: 30%;">Entity ID:</td>
                        <td style="padding: 6px;"><code>{entity.id}</code></td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Type:</td>
                        <td style="padding: 6px;">{entity.get_entity_type_display()}</td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Code:</td>
                        <td style="padding: 6px;">{entity.code or '—'}</td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Display Name:</td>
                        <td style="padding: 6px;">{entity.display_name or '—'}</td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Status:</td>
                        <td style="padding: 6px;">
                            <span style="color: {'#28a745' if entity.is_active else '#dc3545'};">
                                {'● Active' if entity.is_active else '● Inactive'}
                            </span>
                        </td>
                    </tr>
                </table>
            </div>
            '''
        else:
            html = f'''
            <div style="background: #fff3cd; padding: 15px; border-radius: 5px; border-left: 4px solid #ffc107;">
                <h4 style="margin-top: 0; color: #856404;">📸 Snapshot Data (Entity Unlinked)</h4>
                <table style="width: 100%; border-collapse: collapse;">
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold; width: 30%;">Type:</td>
                        <td style="padding: 6px;">{obj.subsidiary_entity_type or '—'}</td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Code:</td>
                        <td style="padding: 6px;">{obj.subsidiary_code or '—'}</td>
                    </tr>
                    <tr style="border-bottom: 1px solid #dee2e6;">
                        <td style="padding: 6px; font-weight: bold;">Name:</td>
                        <td style="padding: 6px;">{obj.subsidiary_name or '—'}</td>
                    </tr>
                </table>
                <p style="color: #856404; margin-bottom: 0; font-size: 12px;">
                    <em>This is historical snapshot data preserved when the journal line was created.</em>
                </p>
            </div>
            '''
        
        return mark_safe(html)
    subsidiary_details_panel.short_description = 'Subsidiary Details'


@admin.register(JournalEntryDraftUpdateInfo)
class JournalEntryDraftUpdateInfoAdmin(admin.ModelAdmin):
    list_display = (
        'journal_entry',
        'drafted_by_user_type',
        'drafted_by_user_id',
        'drafted_by_user_display_name',
        'last_drafted_at',
    )
    list_filter = ('drafted_by_user_type', 'last_drafted_at')
    search_fields = ('journal_entry__doc_no', 'drafted_by_by_user_display_name', 'drafted_by_user_id')
    raw_id_fields = ('journal_entry', 'drafted_by_user_content_type')


@admin.register(JournalEntrySubmittedBy)
class JournalEntrySubmittedByAdmin(admin.ModelAdmin):
    list_display = (
        'journal_entry',
        'submitted_by_user_type',
        'submitted_by_user_id',
        'submitted_by_user_display_name',
        'submitted_at',
    )
    list_filter = ('submitted_by_user_type', 'submitted_at')
    search_fields = ('journal_entry__doc_no', 'submitted_by_user_display_name', 'submitted_by_user_id')
    raw_id_fields = ('journal_entry', 'submitted_by_user_content_type')