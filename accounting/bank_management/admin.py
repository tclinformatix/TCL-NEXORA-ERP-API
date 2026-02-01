"""
Bank Management Admin Configuration
accounting/bank_management/admin.py

Provides admin interface for Bank and BankAccount models with:
- Statistics from cheque management (issued, pending, bounced counts)
- Linked views to related cheques
- Filtering and search capabilities
"""

import csv
from decimal import Decimal
from django.contrib import admin
from django.db.models import Count, Sum, Q
from django.utils.html import format_html
from django.urls import reverse

from .models import Bank, BankAccount


# =============================================================================
# BANK ADMIN
# =============================================================================

@admin.register(Bank)
class BankAdmin(admin.ModelAdmin):
    """Admin configuration for Bank model."""
    
    list_display = (
        'name',
        'short_name',
        'company',
        'total_accounts',
        'created_by',
        'created_at',
    )
    
    list_filter = (
        'company',
        'created_at',
    )
    
    search_fields = (
        'name',
        'short_name',
        'company__company_name',
    )
    
    readonly_fields = (
        'id',
        'created_at',
        'total_accounts',
        'accounts_summary',
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'company', 'name', 'short_name')
        }),
        ('Statistics', {
            'fields': ('total_accounts', 'accounts_summary'),
            'classes': ('collapse',),
        }),
        ('Audit Information', {
            'fields': ('created_by', 'created_at'),
        }),
    )
    
    autocomplete_fields = ('company', 'created_by')
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        qs = qs.annotate(
            _total_accounts=Count('bankaccount', distinct=True)
        )
        return qs
    
    @admin.display(description='Total Accounts', ordering='_total_accounts')
    def total_accounts(self, obj):
        count = getattr(obj, '_total_accounts', None)
        if count is None:
            count = obj.bankaccount_set.count()
        
        if count > 0:
            url = reverse('admin:bank_management_bankaccount_changelist')
            return format_html(
                '<a href="{}?bank__id__exact={}">{} account(s)</a>',
                url, obj.pk, count
            )
        return '0 accounts'
    
    @admin.display(description='Accounts Summary')
    def accounts_summary(self, obj):
        """Display summary of all accounts under this bank."""
        accounts = obj.bankaccount_set.all()
        if not accounts.exists():
            return 'No accounts'
        
        summary_html = '<table style="width:100%; border-collapse: collapse;">'
        summary_html += '<tr style="background:#f0f0f0;"><th>Branch</th><th>Account #</th><th>Type</th></tr>'
        
        for acc in accounts[:10]:  # Limit to 10 for performance
            summary_html += f'<tr><td>{acc.branch_name}</td><td>{acc.account_number}</td><td>{acc.get_account_type_display()}</td></tr>'
        
        if accounts.count() > 10:
            summary_html += f'<tr><td colspan="3">... and {accounts.count() - 10} more</td></tr>'
        
        summary_html += '</table>'
        return format_html(summary_html)


# =============================================================================
# BANK ACCOUNT ADMIN
# =============================================================================

@admin.register(BankAccount)
class BankAccountAdmin(admin.ModelAdmin):
    """
    Admin configuration for BankAccount model.
    Includes cheque statistics and links to cheque management.
    """
    
    list_display = (
        'account_number',
        'bank',
        'branch_name',
        'account_type',
        'tagged_ledger_account',
        'cheques_issued_count',
        'cheques_received_count',
        'pending_clearance_amount',
        'bounced_count',
        'created_at',
    )
    
    list_filter = (
        'account_type',
        'bank__company',
        'bank',
        'city',
        'created_at',
    )
    
    search_fields = (
        'account_number',
        'branch_name',
        'bank__name',
        'bank__company__company_name',
        'city',
    )
    
    readonly_fields = (
        'id',
        'created_at',
        'cheque_statistics',
        'cheque_books_summary',
    )
    
    fieldsets = (
        ('Bank Information', {
            'fields': ('id', 'bank', 'tagged_ledger_account')
        }),
        ('Account Details', {
            'fields': ('branch_name', 'account_number', 'account_type')
        }),
        ('Location', {
            'fields': ('address', 'city', 'zip_code')
        }),
        ('Cheque Statistics', {
            'fields': ('cheque_statistics', 'cheque_books_summary'),
            'classes': ('collapse',),
            'description': 'Statistics from Cheque Management module'
        }),
        ('Timestamps', {
            'fields': ('created_at',),
        }),
    )
    
    autocomplete_fields = ('bank', 'tagged_ledger_account')
    
    def get_queryset(self, request):
        """Annotate queryset with cheque statistics."""
        qs = super().get_queryset(request)
        
        # Import here to avoid circular imports
        try:
            from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
            
            qs = qs.annotate(
                _issued_count=Count(
                    'cheque',
                    filter=Q(cheque__direction=ChequeDirection.ISSUED),
                    distinct=True
                ),
                _received_count=Count(
                    'cheque',
                    filter=Q(cheque__direction=ChequeDirection.RECEIVED),
                    distinct=True
                ),
                _pending_amount=Sum(
                    'cheque__amount',
                    filter=Q(
                        cheque__status__in=[
                            ChequeStatus.ISSUED,
                            ChequeStatus.PRESENTED,
                            ChequeStatus.DEPOSITED,
                        ]
                    )
                ),
                _bounced_count=Count(
                    'cheque',
                    filter=Q(cheque__status=ChequeStatus.BOUNCED),
                    distinct=True
                ),
            )
        except ImportError:
            pass
        
        return qs
    
    @admin.display(description='Issued', ordering='_issued_count')
    def cheques_issued_count(self, obj):
        count = getattr(obj, '_issued_count', None)
        if count is None:
            try:
                from accounting.cheque_management.models import Cheque, ChequeDirection
                count = Cheque.objects.filter(
                    bank_account=obj,
                    direction=ChequeDirection.ISSUED
                ).count()
            except ImportError:
                return '-'
        
        if count > 0:
            try:
                url = reverse('admin:cheque_management_cheque_changelist')
                return format_html(
                    '<a href="{}?bank_account__id__exact={}&direction=ISSUED">{}</a>',
                    url, obj.pk, count
                )
            except Exception:
                return count
        return '0'
    
    @admin.display(description='Received', ordering='_received_count')
    def cheques_received_count(self, obj):
        count = getattr(obj, '_received_count', None)
        if count is None:
            try:
                from accounting.cheque_management.models import Cheque, ChequeDirection
                count = Cheque.objects.filter(
                    bank_account=obj,
                    direction=ChequeDirection.RECEIVED
                ).count()
            except ImportError:
                return '-'
        
        if count > 0:
            try:
                url = reverse('admin:cheque_management_cheque_changelist')
                return format_html(
                    '<a href="{}?bank_account__id__exact={}&direction=RECEIVED">{}</a>',
                    url, obj.pk, count
                )
            except Exception:
                return count
        return '0'
    
    @admin.display(description='Pending Amount', ordering='_pending_amount')
    def pending_clearance_amount(self, obj):
        amount = getattr(obj, '_pending_amount', None)
        if amount is None:
            try:
                from accounting.cheque_management.models import Cheque, ChequeStatus
                amount = Cheque.objects.filter(
                    bank_account=obj,
                    status__in=[
                        ChequeStatus.ISSUED,
                        ChequeStatus.PRESENTED,
                        ChequeStatus.DEPOSITED,
                    ]
                ).aggregate(total=Sum('amount'))['total'] or Decimal('0.00')
            except ImportError:
                return '-'
        
        if amount:
            return format_html('<span style="color:#e67e22;">{:,.2f}</span>', amount)
        return '0.00'
    
    @admin.display(description='Bounced', ordering='_bounced_count')
    def bounced_count(self, obj):
        count = getattr(obj, '_bounced_count', None)
        if count is None:
            try:
                from accounting.cheque_management.models import Cheque, ChequeStatus
                count = Cheque.objects.filter(
                    bank_account=obj,
                    status=ChequeStatus.BOUNCED
                ).count()
            except ImportError:
                return '-'
        
        if count > 0:
            return format_html('<span style="color:#e74c3c;">{}</span>', count)
        return '0'
    
    @admin.display(description='Cheque Statistics')
    def cheque_statistics(self, obj):
        """Detailed cheque statistics for the detail view."""
        try:
            from accounting.cheque_management.models import Cheque, ChequeDirection, ChequeStatus
            
            cheques = Cheque.objects.filter(bank_account=obj)
            
            stats = {
                'total': cheques.count(),
                'issued': cheques.filter(direction=ChequeDirection.ISSUED).count(),
                'received': cheques.filter(direction=ChequeDirection.RECEIVED).count(),
                'issued_amount': cheques.filter(direction=ChequeDirection.ISSUED).aggregate(
                    total=Sum('amount'))['total'] or Decimal('0.00'),
                'received_amount': cheques.filter(direction=ChequeDirection.RECEIVED).aggregate(
                    total=Sum('amount'))['total'] or Decimal('0.00'),
                'cleared': cheques.filter(status=ChequeStatus.CLEARED).count(),
                'bounced': cheques.filter(status=ChequeStatus.BOUNCED).count(),
                'pending': cheques.filter(status__in=[
                    ChequeStatus.ISSUED, ChequeStatus.PRESENTED, 
                    ChequeStatus.DEPOSITED
                ]).count(),
                'pending_amount': cheques.filter(status__in=[
                    ChequeStatus.ISSUED, ChequeStatus.PRESENTED, 
                    ChequeStatus.DEPOSITED
                ]).aggregate(total=Sum('amount'))['total'] or Decimal('0.00'),
            }
            
            html = '''
            <table style="width:100%; border-collapse:collapse; margin:10px 0;">
                <tr style="background:#3498db; color:white;">
                    <th colspan="2" style="padding:8px;">Cheque Statistics</th>
                </tr>
                <tr><td style="padding:5px;">Total Cheques</td><td style="padding:5px;"><strong>{total}</strong></td></tr>
                <tr style="background:#f9f9f9;"><td style="padding:5px;">Issued</td><td style="padding:5px;">{issued} ({issued_amount:,.2f})</td></tr>
                <tr><td style="padding:5px;">Received</td><td style="padding:5px;">{received} ({received_amount:,.2f})</td></tr>
                <tr style="background:#f9f9f9;"><td style="padding:5px;">Cleared</td><td style="padding:5px;"><span style="color:#27ae60;">{cleared}</span></td></tr>
                <tr><td style="padding:5px;">Pending</td><td style="padding:5px;"><span style="color:#e67e22;">{pending} ({pending_amount:,.2f})</span></td></tr>
                <tr style="background:#f9f9f9;"><td style="padding:5px;">Bounced</td><td style="padding:5px;"><span style="color:#e74c3c;">{bounced}</span></td></tr>
            </table>
            '''.format(**stats)
            
            return format_html(html)
            
        except ImportError:
            return 'Cheque management module not available'
    
    @admin.display(description='Cheque Books')
    def cheque_books_summary(self, obj):
        """Summary of cheque books linked to this account."""
        try:
            from accounting.cheque_management.models import ChequeBook, ChequeBookStatus
            
            books = ChequeBook.objects.filter(bank_account=obj)
            
            if not books.exists():
                return 'No cheque books'
            
            html = '<table style="width:100%; border-collapse:collapse;">'
            html += '<tr style="background:#f0f0f0;"><th>Book Name</th><th>Pages</th><th>Status</th></tr>'
            
            for book in books[:5]:
                status_color = '#27ae60' if book.status == ChequeBookStatus.ACTIVE else '#95a5a6'
                html += f'''
                <tr>
                    <td style="padding:5px;">{book.cheque_book_name or book.cheque_book_no}</td>
                    <td style="padding:5px;">{book.first_page_number} - {book.last_page_number}</td>
                    <td style="padding:5px;"><span style="color:{status_color};">{book.get_status_display()}</span></td>
                </tr>
                '''
            
            if books.count() > 5:
                html += f'<tr><td colspan="3">... and {books.count() - 5} more</td></tr>'
            
            html += '</table>'
            return format_html(html)
            
        except ImportError:
            return 'Cheque management module not available'