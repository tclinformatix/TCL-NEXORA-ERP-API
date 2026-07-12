"""
Cheque Management Admin Configuration
accounting/cheque_management/admin.py

Provides admin interface for Cheque Management models with:
- ChequeBook with inline ChequeLeaf management
- Cheque with bulk actions (cancel, void) and export (CSV, PDF)
- DepositSlip with inline DepositSlipItem
- Company-level statistics
- Status tracking and history
"""

import csv
from decimal import Decimal
from io import BytesIO
from datetime import datetime

from django.contrib import admin
from django.db.models import Count, Sum, Q
from django.utils.html import format_html
from django.urls import reverse
from django.http import HttpResponse
from django.utils import timezone
from django.contrib import messages
from django.utils.timezone import localtime, now
from .models import (
    ChequeBook, ChequeBookStatus,
    ChequeLeaf, ChequeLeafStatus,
    Cheque, ChequeDirection, ChequeStatus,
    ChequeStatusHistory,
    DepositSlip, DepositSlipItem,
    BounceReason,
)


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def get_company_cheque_statistics(company):
    """Get comprehensive cheque statistics for a company."""
    cheques = Cheque.objects.filter(company=company)
    
    return {
        'total_cheques': cheques.count(),
        'issued_count': cheques.filter(direction=ChequeDirection.ISSUED).count(),
        'issued_amount': cheques.filter(direction=ChequeDirection.ISSUED).aggregate(
            total=Sum('amount'))['total'] or Decimal('0.00'),
        'received_count': cheques.filter(direction=ChequeDirection.RECEIVED).count(),
        'received_amount': cheques.filter(direction=ChequeDirection.RECEIVED).aggregate(
            total=Sum('amount'))['total'] or Decimal('0.00'),
        'cleared_count': cheques.filter(status=ChequeStatus.CLEARED).count(),
        'cleared_amount': cheques.filter(status=ChequeStatus.CLEARED).aggregate(
            total=Sum('amount'))['total'] or Decimal('0.00'),
        'pending_count': cheques.filter(status__in=[
            ChequeStatus.ISSUED, ChequeStatus.PRESENTED, ChequeStatus.DEPOSITED
        ]).count(),
        'pending_amount': cheques.filter(status__in=[
            ChequeStatus.ISSUED, ChequeStatus.PRESENTED, ChequeStatus.DEPOSITED
        ]).aggregate(total=Sum('amount'))['total'] or Decimal('0.00'),
        'bounced_count': cheques.filter(status=ChequeStatus.BOUNCED).count(),
        'bounced_amount': cheques.filter(status=ChequeStatus.BOUNCED).aggregate(
            total=Sum('amount'))['total'] or Decimal('0.00'),
    }


# =============================================================================
# INLINES
# =============================================================================

class ChequeLeafInline(admin.TabularInline):
    """Inline for managing cheque leaves within a cheque book."""
    model = ChequeLeaf
    extra = 0
    min_num = 0
    
    fields = (
        'cheque_page_number',
        'numeric_number',
        'status',
        'used_at',
        'linked_cheque',
    )
    
    readonly_fields = ('used_at', 'linked_cheque')
    
    ordering = ('numeric_number',)
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.select_related('cheque_book')
    
    @admin.display(description='Linked Cheque')
    def linked_cheque(self, obj):
        """Show linked cheque if any."""
        try:
            cheque = Cheque.objects.filter(cheque_leaf=obj).first()
            if cheque:
                url = reverse('admin:cheque_management_cheque_change', args=[cheque.pk])
                return format_html('<a href="{}">{}</a>', url, cheque.cheque_number)
        except Exception:
            pass
        return '-'


class ChequeStatusHistoryInline(admin.TabularInline):
    """Inline for viewing cheque status history."""
    model = ChequeStatusHistory
    extra = 0
    max_num = 0  # Read-only, no adding
    can_delete = False
    
    fields = (
        'from_status',
        'to_status',
        'action_note',
        'acted_by',
        'acted_at',
    )
    
    readonly_fields = fields
    
    ordering = ('-acted_at',)
    
    def has_add_permission(self, request, obj=None):
        return False


class DepositSlipItemInline(admin.TabularInline):
    """Inline for managing deposit slip items."""
    model = DepositSlipItem
    extra = 1
    min_num = 0
    
    fields = ('cheque', 'cheque_details')
    readonly_fields = ('cheque_details',)
    
    autocomplete_fields = ('cheque',)
    
    @admin.display(description='Cheque Details')
    def cheque_details(self, obj):
        if obj.cheque:
            return format_html(
                '{} | {} | {:,.3f}',
                obj.cheque.cheque_number,
                obj.cheque.get_status_display(),
                obj.cheque.amount
            )
        return '-'


# =============================================================================
# CHEQUE BOOK ADMIN
# =============================================================================

@admin.register(ChequeBook)
class ChequeBookAdmin(admin.ModelAdmin):
    """Admin configuration for ChequeBook with leaf statistics and management."""
    
    list_display = (
        'cheque_book_name',
        'cheque_book_no',
        'bank_account',
        'page_range',
        'total_pages',
        'used_leaves_count',
        'available_leaves_count',
        'void_leaves_count',
        'status',
        'created_at',
    )
    
    list_filter = (
        'status',
        'bank_account__bank__company',
        'bank_account__bank',
        'created_at',
    )
    
    search_fields = (
        'cheque_book_name',
        'cheque_book_no',
        'prefix',
        'bank_account__account_number',
        'bank_account__bank__name',
    )
    
    readonly_fields = (
        'id',
        'total_pages',
        'created_at',
        'leaves_statistics',
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'bank_account', 'cheque_book_no', 'cheque_book_name', 'prefix')
        }),
        ('Page Configuration', {
            'fields': ('first_page_number', 'last_page_number', 'total_pages')
        }),
        ('Status & Description', {
            'fields': ('status', 'description')
        }),
        ('Leaves Statistics', {
            'fields': ('leaves_statistics',),
            'classes': ('collapse',),
        }),
        ('Timestamps', {
            'fields': ('created_at',),
        }),
    )
    
    inlines = [ChequeLeafInline]
    autocomplete_fields = ('bank_account',)
    
    actions = ['generate_leaves', 'close_cheque_book', 'reactivate_cheque_book']
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        qs = qs.annotate(
            _used_count=Count(
                'leaves',
                filter=Q(leaves__status=ChequeLeafStatus.USED),
                distinct=True
            ),
            _available_count=Count(
                'leaves',
                filter=Q(leaves__status=ChequeLeafStatus.AVAILABLE),
                distinct=True
            ),
            _void_count=Count(
                'leaves',
                filter=Q(leaves__status=ChequeLeafStatus.VOID),
                distinct=True
            ),
        )
        return qs.select_related('bank_account', 'bank_account__bank')
    
    @admin.display(description='Page Range')
    def page_range(self, obj):
        return f"{obj.first_page_number} - {obj.last_page_number}"
    
    @admin.display(description='Used', ordering='_used_count')
    def used_leaves_count(self, obj):
        count = getattr(obj, '_used_count', None)
        if count is None:
            count = obj.leaves.filter(status=ChequeLeafStatus.USED).count()
        return format_html('<span style="color:#3498db;">{}</span>', count)
    
    @admin.display(description='Available', ordering='_available_count')
    def available_leaves_count(self, obj):
        count = getattr(obj, '_available_count', None)
        if count is None:
            count = obj.leaves.filter(status=ChequeLeafStatus.AVAILABLE).count()
        return format_html('<span style="color:#27ae60;">{}</span>', count)
    
    @admin.display(description='Void', ordering='_void_count')
    def void_leaves_count(self, obj):
        count = getattr(obj, '_void_count', None)
        if count is None:
            count = obj.leaves.filter(status=ChequeLeafStatus.VOID).count()
        if count > 0:
            return format_html('<span style="color:#e74c3c;">{}</span>', count)
        return '0'
    
    @admin.display(description='Leaves Statistics')
    def leaves_statistics(self, obj):
        """Detailed leaves statistics for detail view."""
        leaves = obj.leaves.all()
        total_generated = leaves.count()
        
        stats = {
            'total_pages': obj.total_pages,
            'generated': total_generated,
            'not_generated': obj.total_pages - total_generated,
            'available': leaves.filter(status=ChequeLeafStatus.AVAILABLE).count(),
            'used': leaves.filter(status=ChequeLeafStatus.USED).count(),
            'void': leaves.filter(status=ChequeLeafStatus.VOID).count(),
        }
        
        html = '''
        <table style="width:100%; border-collapse:collapse; margin:10px 0;">
            <tr style="background:#9b59b6; color:white;">
                <th colspan="2" style="padding:8px;">Cheque Leaves Statistics</th>
            </tr>
            <tr><td style="padding:5px;">Total Pages in Book</td><td style="padding:5px;"><strong>{total_pages}</strong></td></tr>
            <tr style="background:#f9f9f9;"><td style="padding:5px;">Leaves Generated</td><td style="padding:5px;">{generated}</td></tr>
            <tr><td style="padding:5px;">Not Yet Generated</td><td style="padding:5px;">{not_generated}</td></tr>
            <tr style="background:#f9f9f9;"><td style="padding:5px;">Available</td><td style="padding:5px;"><span style="color:#27ae60;">{available}</span></td></tr>
            <tr><td style="padding:5px;">Used</td><td style="padding:5px;"><span style="color:#3498db;">{used}</span></td></tr>
            <tr style="background:#f9f9f9;"><td style="padding:5px;">Void</td><td style="padding:5px;"><span style="color:#e74c3c;">{void}</span></td></tr>
        </table>
        '''.format(**stats)
        
        return format_html(html)
    
    # -------------------------------------------------------------------------
    # BULK ACTIONS
    # -------------------------------------------------------------------------
    
    @admin.action(description='Generate all leaves for selected cheque books')
    def generate_leaves(self, request, queryset):
        """Auto-generate all cheque leaves for selected books."""
        total_created = 0
        
        for book in queryset:
            existing_numbers = set(
                book.leaves.values_list('numeric_number', flat=True)
            )
            
            leaves_to_create = []
            for num in range(book.first_page_number, book.last_page_number + 1):
                if num not in existing_numbers:
                    page_number = f"{book.prefix}{num}" if book.prefix else str(num)
                    leaves_to_create.append(
                        ChequeLeaf(
                            cheque_book=book,
                            cheque_page_number=page_number,
                            numeric_number=num,
                            status=ChequeLeafStatus.AVAILABLE,
                        )
                    )
            
            if leaves_to_create:
                ChequeLeaf.objects.bulk_create(leaves_to_create)
                total_created += len(leaves_to_create)
        
        self.message_user(
            request,
            f"Successfully created {total_created} cheque leaves.",
            messages.SUCCESS
        )
    
    @admin.action(description='Close selected cheque books')
    def close_cheque_book(self, request, queryset):
        """Close selected cheque books."""
        updated = queryset.update(status=ChequeBookStatus.CLOSED)
        self.message_user(
            request,
            f"Successfully closed {updated} cheque book(s).",
            messages.SUCCESS
        )
    
    @admin.action(description='Reactivate selected cheque books')
    def reactivate_cheque_book(self, request, queryset):
        """Reactivate closed cheque books."""
        updated = queryset.filter(status=ChequeBookStatus.CLOSED).update(
            status=ChequeBookStatus.ACTIVE
        )
        self.message_user(
            request,
            f"Successfully reactivated {updated} cheque book(s).",
            messages.SUCCESS
        )


# =============================================================================
# CHEQUE LEAF ADMIN (Standalone for bulk operations)
# =============================================================================

@admin.register(ChequeLeaf)
class ChequeLeafAdmin(admin.ModelAdmin):
    """Standalone admin for ChequeLeaf - mainly for bulk void operations."""
    
    list_display = (
        'cheque_page_number',
        'numeric_number',
        'cheque_book',
        'status',
        'used_at',
    )
    
    list_filter = (
        'status',
        'cheque_book__bank_account__bank__company',
        'cheque_book',
    )
    
    search_fields = (
        'cheque_page_number',
        'cheque_book__cheque_book_name',
        'cheque_book__bank_account__account_number',
    )
    
    readonly_fields = ('used_at',)
    
    actions = ['void_leaves', 'mark_as_available']
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'cheque_book',
            'cheque_book__bank_account',
            'cheque_book__bank_account__bank'
        )
    
    @admin.action(description='Void selected cheque leaves')
    def void_leaves(self, request, queryset):
        """Void selected cheque leaves."""
        # Only void leaves that are available (not used)
        available_leaves = queryset.filter(status=ChequeLeafStatus.AVAILABLE)
        updated = available_leaves.update(status=ChequeLeafStatus.VOID)
        
        skipped = queryset.count() - updated
        msg = f"Successfully voided {updated} cheque leaves."
        if skipped > 0:
            msg += f" Skipped {skipped} leaves (not available status)."
        
        self.message_user(request, msg, messages.SUCCESS if updated > 0 else messages.WARNING)
    
    @admin.action(description='Mark selected leaves as available')
    def mark_as_available(self, request, queryset):
        """Mark voided leaves as available again."""
        # Only change void leaves back to available
        void_leaves = queryset.filter(status=ChequeLeafStatus.VOID)
        updated = void_leaves.update(status=ChequeLeafStatus.AVAILABLE)
        
        skipped = queryset.count() - updated
        msg = f"Successfully marked {updated} cheque leaves as available."
        if skipped > 0:
            msg += f" Skipped {skipped} leaves (not void status)."
        
        self.message_user(request, msg, messages.SUCCESS if updated > 0 else messages.WARNING)


# =============================================================================
# CHEQUE ADMIN
# =============================================================================

@admin.register(Cheque)
class ChequeAdmin(admin.ModelAdmin):
    """
    Comprehensive Cheque admin with:
    - Filtering by status, direction, dates, bank
    - Bulk actions for cancellation
    - CSV and PDF export
    - Company-level statistics
    """
    
    list_display = (
        'cheque_number',
        'direction_badge',
        'status_badge',
        'amount_display',
        'bank_account',
        'project',
        'cheque_date',
        'party_name',
        'is_post_dated',
        'created_at',
    )
    
    list_filter = (
        'direction',
        'status',
        'is_post_dated',
        'company',
        'bank_account__bank',
        'bank_account',
        'project',
        ('cheque_date', admin.DateFieldListFilter),
        ('clearing_date', admin.DateFieldListFilter),
        ('created_at', admin.DateFieldListFilter),
    )
    
    search_fields = (
        'cheque_number',
        'payee_name',
        'drawer_name',
        'bank_reference',
        'bank_account__account_number',
        'bank_account__bank__name',
        'project__project_name',
    )
    
    readonly_fields = (
        'id',
        'print_count',
        'posted_at',
        'created_at',
        'company_statistics',
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'direction', 'project', 'account', 'subsidiary_entity')
        }),
        ('Cheque Details', {
            'fields': (
                'cheque_number', 'amount', 'cheque_date',
                'received_or_issued_date', 'clearing_date', 'is_post_dated'
            )
        }),
        ('Bank & Book', {
            'fields': ('bank_account', 'journal_type', 'cheque_book', 'cheque_leaf')
        }),
        ('Party Information', {
            'fields': ('payee_name', 'drawer_name')
        }),
        ('Status & Dates', {
            'fields': (
                'status',
                'presented_date', 'deposited_date', 'cleared_date', 'bounced_date'
            )
        }),
        ('Bounce Details', {
            'fields': ('bounce_reason', 'bounce_note'),
            'classes': ('collapse',),
        }),
        ('References & Notes', {
            'fields': ('bank_reference', 'remarks', 'print_count')
        }),
        ('Accounting', {
            'fields': ('posted_journal_id', 'posted_at'),
            'classes': ('collapse',),
        }),
        ('Company Statistics', {
            'fields': ('company_statistics',),
            'classes': ('collapse',),
            'description': 'Overall cheque statistics for this company'
        }),
        ('Timestamps', {
            'fields': ('created_at',),
        }),
    )
    
    inlines = [ChequeStatusHistoryInline]
    
    autocomplete_fields = (
        'company', 'project', 'account', 'subsidiary_entity',
        'bank_account', 'journal_type', 'cheque_book', 'cheque_leaf'
    )
    
    date_hierarchy = 'cheque_date'
    
    actions = [
        'cancel_cheques',
        'mark_as_cleared',
        'mark_as_bounced',
        'export_to_csv',
        'export_to_pdf',
    ]
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'company',
            'project',
            'account',
            'bank_account',
            'bank_account__bank',
            'cheque_book',
            'cheque_leaf',
        )
    
    @admin.display(description='Direction')
    def direction_badge(self, obj):
        colors = {
            ChequeDirection.ISSUED: '#e74c3c',
            ChequeDirection.RECEIVED: '#27ae60',
        }
        color = colors.get(obj.direction, '#95a5a6')
        return format_html(
            '<span style="background:{}; color:white; padding:3px 8px; border-radius:3px; font-size:11px;">{}</span>',
            color, obj.get_direction_display()
        )
    
    @admin.display(description='Status')
    def status_badge(self, obj):
        colors = {
            ChequeStatus.DRAFT: '#95a5a6',
            ChequeStatus.ISSUED: '#3498db',
            ChequeStatus.RECEIVED: '#3498db',
            ChequeStatus.PRESENTED: '#f39c12',
            ChequeStatus.DEPOSITED: '#f39c12',
            ChequeStatus.CLEARED: '#27ae60',
            ChequeStatus.BOUNCED: '#e74c3c',
            ChequeStatus.STOPPED: '#e74c3c',
            ChequeStatus.CANCELLED: '#7f8c8d',
        }
        color = colors.get(obj.status, '#95a5a6')
        return format_html(
            '<span style="background:{}; color:white; padding:3px 8px; border-radius:3px; font-size:11px;">{}</span>',
            color, obj.get_status_display()
        )
    
    @admin.display(description='Amount', ordering='amount')
    def amount_display(self, obj):
        return format_html('<strong>{:,.3f}</strong>', obj.amount)
    
    @admin.display(description='Party')
    def party_name(self, obj):
        if obj.direction == ChequeDirection.ISSUED:
            return obj.payee_name or '-'
        return obj.drawer_name or '-'
    
    @admin.display(description='Company Statistics')
    def company_statistics(self, obj):
        """Display company-level cheque statistics."""
        if not obj.company:
            return 'No company selected'
        
        stats = get_company_cheque_statistics(obj.company)
        
        html = '''
        <table style="width:100%; border-collapse:collapse; margin:10px 0; max-width:600px;">
            <tr style="background:#2c3e50; color:white;">
                <th colspan="3" style="padding:8px;">Company: {company_name}</th>
            </tr>
            <tr style="background:#f0f0f0;">
                <th style="padding:5px;">Category</th>
                <th style="padding:5px;">Count</th>
                <th style="padding:5px;">Amount</th>
            </tr>
            <tr><td style="padding:5px;">Total Cheques</td><td style="padding:5px;"><strong>{total_cheques}</strong></td><td style="padding:5px;">-</td></tr>
            <tr style="background:#f9f9f9;">
                <td style="padding:5px;">Issued</td>
                <td style="padding:5px;"><span style="color:#e74c3c;">{issued_count}</span></td>
                <td style="padding:5px;"><span style="color:#e74c3c;">{issued_amount:,.3f}</span></td>
            </tr>
            <tr>
                <td style="padding:5px;">Received</td>
                <td style="padding:5px;"><span style="color:#27ae60;">{received_count}</span></td>
                <td style="padding:5px;"><span style="color:#27ae60;">{received_amount:,.3f}</span></td>
            </tr>
            <tr style="background:#f9f9f9;">
                <td style="padding:5px;">Cleared</td>
                <td style="padding:5px;">{cleared_count}</td>
                <td style="padding:5px;">{cleared_amount:,.3f}</td>
            </tr>
            <tr>
                <td style="padding:5px;">Pending</td>
                <td style="padding:5px;"><span style="color:#f39c12;">{pending_count}</span></td>
                <td style="padding:5px;"><span style="color:#f39c12;">{pending_amount:,.3f}</span></td>
            </tr>
            <tr style="background:#f9f9f9;">
                <td style="padding:5px;">Bounced</td>
                <td style="padding:5px;"><span style="color:#e74c3c;">{bounced_count}</span></td>
                <td style="padding:5px;"><span style="color:#e74c3c;">{bounced_amount:,.3f}</span></td>
            </tr>
        </table>
        '''.format(company_name=obj.company.company_name, **stats)
        
        return format_html(html)
    
    # -------------------------------------------------------------------------
    # BULK ACTIONS
    # -------------------------------------------------------------------------
    
    @admin.action(description='Cancel selected cheques')
    def cancel_cheques(self, request, queryset):
        """Cancel selected cheques (only draft/issued/received status)."""
        cancellable_statuses = [
            ChequeStatus.DRAFT,
            ChequeStatus.ISSUED,
            ChequeStatus.RECEIVED,
        ]
        
        cancellable = queryset.filter(status__in=cancellable_statuses)
        count = cancellable.count()
        
        for cheque in cancellable:
            old_status = cheque.status
            cheque.status = ChequeStatus.CANCELLED
            cheque.save()
            
            # Create history record
            ChequeStatusHistory.objects.create(
                cheque=cheque,
                from_status=old_status,
                to_status=ChequeStatus.CANCELLED,
                action_note=f"Bulk cancelled via admin by {request.user}",
                acted_by=request.user,
            )
        
        skipped = queryset.count() - count
        msg = f"Successfully cancelled {count} cheque(s)."
        if skipped > 0:
            msg += f" Skipped {skipped} cheque(s) (invalid status for cancellation)."
        
        self.message_user(request, msg, messages.SUCCESS if count > 0 else messages.WARNING)
    
    @admin.action(description='Mark selected cheques as cleared')
    def mark_as_cleared(self, request, queryset):
        """Mark presented/deposited cheques as cleared."""
        clearable_statuses = [ChequeStatus.PRESENTED, ChequeStatus.DEPOSITED]
        clearable = queryset.filter(status__in=clearable_statuses)
        count = clearable.count()
        
        now = timezone.now()
        for cheque in clearable:
            old_status = cheque.status
            cheque.status = ChequeStatus.CLEARED
            cheque.cleared_date = now.date()
            cheque.save()
            
            ChequeStatusHistory.objects.create(
                cheque=cheque,
                from_status=old_status,
                to_status=ChequeStatus.CLEARED,
                action_note=f"Bulk marked as cleared via admin by {request.user}",
                acted_by=request.user,
            )
        
        skipped = queryset.count() - count
        msg = f"Successfully cleared {count} cheque(s)."
        if skipped > 0:
            msg += f" Skipped {skipped} cheque(s) (must be presented/deposited first)."
        
        self.message_user(request, msg, messages.SUCCESS if count > 0 else messages.WARNING)
    
    @admin.action(description='Mark selected cheques as bounced')
    def mark_as_bounced(self, request, queryset):
        """Mark presented/deposited cheques as bounced."""
        bounceable_statuses = [ChequeStatus.PRESENTED, ChequeStatus.DEPOSITED]
        bounceable = queryset.filter(status__in=bounceable_statuses)
        count = bounceable.count()
        
        now = timezone.now()
        for cheque in bounceable:
            old_status = cheque.status
            cheque.status = ChequeStatus.BOUNCED
            cheque.bounced_date = now.date()
            cheque.bounce_reason = BounceReason.OTHER
            cheque.bounce_note = f"Bulk marked as bounced via admin"
            cheque.save()
            
            ChequeStatusHistory.objects.create(
                cheque=cheque,
                from_status=old_status,
                to_status=ChequeStatus.BOUNCED,
                action_note=f"Bulk marked as bounced via admin by {request.user}",
                acted_by=request.user,
            )
        
        skipped = queryset.count() - count
        msg = f"Successfully marked {count} cheque(s) as bounced."
        if skipped > 0:
            msg += f" Skipped {skipped} cheque(s) (must be presented/deposited first)."
        
        self.message_user(request, msg, messages.SUCCESS if count > 0 else messages.WARNING)
    
    # -------------------------------------------------------------------------
    # EXPORT ACTIONS
    # -------------------------------------------------------------------------
    
    @admin.action(description='Export selected cheques to CSV')
    def export_to_csv(self, request, queryset):
        """Export selected cheques to CSV file."""
        response = HttpResponse(content_type='text/csv')
        timestamp = localtime(now()).strftime('%Y%m%d_%H%M%S')
        response['Content-Disposition'] = f'attachment; filename="cheques_export_{timestamp}.csv"'
        
        writer = csv.writer(response)
        
        # Header row
        writer.writerow([
            'Cheque Number',
            'Direction',
            'Status',
            'Amount',
            'Bank',
            'Account Number',
            'Cheque Date',
            'Clearing Date',
            'Project',
            'Payee/Drawer',
            'Is Post-Dated',
            'Presented Date',
            'Deposited Date',
            'Cleared Date',
            'Bounced Date',
            'Bounce Reason',
            'Bank Reference',
            'Remarks',
            'Created At',
        ])
        
        # Data rows
        for cheque in queryset.select_related(
            'bank_account', 'bank_account__bank', 'project'
        ):
            party = cheque.payee_name if cheque.direction == ChequeDirection.ISSUED else cheque.drawer_name
            
            writer.writerow([
                cheque.cheque_number,
                cheque.get_direction_display(),
                cheque.get_status_display(),
                str(cheque.amount),
                cheque.bank_account.bank.name if cheque.bank_account else '',
                cheque.bank_account.account_number if cheque.bank_account else '',
                cheque.cheque_date.strftime('%Y-%m-%d') if cheque.cheque_date else '',
                cheque.clearing_date.strftime('%Y-%m-%d') if cheque.clearing_date else '',
                cheque.project.project_name if cheque.project else '',
                party,
                'Yes' if cheque.is_post_dated else 'No',
                cheque.presented_date.strftime('%Y-%m-%d') if cheque.presented_date else '',
                cheque.deposited_date.strftime('%Y-%m-%d') if cheque.deposited_date else '',
                cheque.cleared_date.strftime('%Y-%m-%d') if cheque.cleared_date else '',
                cheque.bounced_date.strftime('%Y-%m-%d') if cheque.bounced_date else '',
                cheque.get_bounce_reason_display() if cheque.bounce_reason else '',
                cheque.bank_reference,
                cheque.remarks,
                cheque.created_at.strftime('%Y-%m-%d %H:%M:%S'),
            ])
        
        self.message_user(
            request,
            f"Exported {queryset.count()} cheque(s) to CSV.",
            messages.SUCCESS
        )
        return response
    
    @admin.action(description='Export selected cheques to PDF')
    def export_to_pdf(self, request, queryset):
        """Export selected cheques to PDF file."""
        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import inch
            from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        except ImportError:
            self.message_user(
                request,
                "PDF export requires 'reportlab' library. Please install it with: pip install reportlab",
                messages.ERROR
            )
            return
        
        buffer = BytesIO()
        doc = SimpleDocTemplate(
            buffer,
            pagesize=landscape(A4),
            rightMargin=30,
            leftMargin=30,
            topMargin=30,
            bottomMargin=30
        )
        
        elements = []
        styles = getSampleStyleSheet()
        
        # Title
        title_style = ParagraphStyle(
            'CustomTitle',
            parent=styles['Heading1'],
            fontSize=16,
            spaceAfter=20,
        )
        elements.append(Paragraph('Cheque Export Report', title_style))
        elements.append(Paragraph(
            f'Generated: {localtime(now()).strftime("%Y-%m-%d %H:%M:%S")} | Total: {queryset.count()} cheques',
            styles['Normal']
        ))
        elements.append(Spacer(1, 20))
        
        # Table data
        headers = [
            'Cheque #', 'Direction', 'Status', 'Amount',
            'Bank', 'Date', 'Party', 'Post-Dated'
        ]
        data = [headers]
        
        for cheque in queryset.select_related('bank_account', 'bank_account__bank'):
            party = cheque.payee_name if cheque.direction == ChequeDirection.ISSUED else cheque.drawer_name
            data.append([
                cheque.cheque_number,
                cheque.get_direction_display(),
                cheque.get_status_display(),
                f"{cheque.amount:,.3f}",
                cheque.bank_account.bank.name if cheque.bank_account else '-',
                cheque.cheque_date.strftime('%Y-%m-%d') if cheque.cheque_date else '-',
                party[:20] + '...' if len(party) > 20 else party,
                'Yes' if cheque.is_post_dated else 'No',
            ])
        
        # Create table
        col_widths = [80, 60, 70, 80, 100, 80, 120, 50]
        table = Table(data, colWidths=col_widths)
        
        table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#2c3e50')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('BOTTOMPADDING', (0, 0), (-1, 0), 12),
            ('BACKGROUND', (0, 1), (-1, -1), colors.white),
            ('TEXTCOLOR', (0, 1), (-1, -1), colors.black),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 8),
            ('ALIGN', (3, 1), (3, -1), 'RIGHT'),  # Amount column right-aligned
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9f9f9')]),
        ]))
        
        elements.append(table)
        
        # Summary
        elements.append(Spacer(1, 20))
        
        total_amount = sum(c.amount for c in queryset)
        issued_amount = sum(c.amount for c in queryset if c.direction == ChequeDirection.ISSUED)
        received_amount = sum(c.amount for c in queryset if c.direction == ChequeDirection.RECEIVED)
        
        summary_data = [
            ['Summary', ''],
            ['Total Cheques', str(queryset.count())],
            ['Total Amount', f"{total_amount:,.3f}"],
            ['Issued Amount', f"{issued_amount:,.3f}"],
            ['Received Amount', f"{received_amount:,.3f}"],
        ]
        
        summary_table = Table(summary_data, colWidths=[120, 120])
        summary_table.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#3498db')),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.whitesmoke),
            ('SPAN', (0, 0), (-1, 0)),
            ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ]))
        
        elements.append(summary_table)
        
        doc.build(elements)
        
        buffer.seek(0)
        response = HttpResponse(buffer.getvalue(), content_type='application/pdf')
        timestamp = localtime(now()).strftime('%Y%m%d_%H%M%S')
        response['Content-Disposition'] = f'attachment; filename="cheques_export_{timestamp}.pdf"'
        
        self.message_user(
            request,
            f"Exported {queryset.count()} cheque(s) to PDF.",
            messages.SUCCESS
        )
        return response


# =============================================================================
# CHEQUE STATUS HISTORY ADMIN
# =============================================================================

@admin.register(ChequeStatusHistory)
class ChequeStatusHistoryAdmin(admin.ModelAdmin):
    """Read-only admin for viewing cheque status history."""
    
    list_display = (
        'cheque',
        'from_status',
        'to_status',
        'acted_by',
        'acted_at',
    )
    
    list_filter = (
        'from_status',
        'to_status',
        'acted_at',
        'cheque__company',
    )
    
    search_fields = (
        'cheque__cheque_number',
        'action_note',
        'acted_by__username',
    )
    
    readonly_fields = (
        'cheque',
        'from_status',
        'to_status',
        'action_note',
        'acted_by',
        'acted_at',
    )
    
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return False
    
    def has_delete_permission(self, request, obj=None):
        return False


# =============================================================================
# DEPOSIT SLIP ADMIN
# =============================================================================

@admin.register(DepositSlip)
class DepositSlipAdmin(admin.ModelAdmin):
    """Admin configuration for DepositSlip with inline items."""
    
    list_display = (
        'slip_number',
        'company',
        'bank_account_id',
        'deposit_date',
        'total_cheques',
        'total_amount',
        'posted_journal_id',
        'created_at',
    )
    
    list_filter = (
        'company',
        'bank_account_id__bank',
        ('deposit_date', admin.DateFieldListFilter),
        ('created_at', admin.DateFieldListFilter),
    )
    
    search_fields = (
        'slip_number',
        'company__company_name',
        'bank_account_id__account_number',
        'remarks',
    )
    
    readonly_fields = (
        'created_at',
        'total_cheques',
        'total_amount',
    )
    
    fieldsets = (
        ('Basic Information', {
            'fields': ('company', 'bank_account_id', 'slip_number', 'deposit_date')
        }),
        ('Summary', {
            'fields': ('total_cheques', 'total_amount'),
        }),
        ('Accounting', {
            'fields': ('posted_journal_id',),
            'classes': ('collapse',),
        }),
        ('Notes', {
            'fields': ('remarks',),
        }),
        ('Timestamps', {
            'fields': ('created_at',),
        }),
    )
    
    inlines = [DepositSlipItemInline]
    autocomplete_fields = ('company', 'bank_account_id', 'posted_journal_id')
    date_hierarchy = 'deposit_date'
    
    def get_queryset(self, request):
        qs = super().get_queryset(request)
        qs = qs.annotate(
            _total_cheques=Count('items', distinct=True),
            _total_amount=Sum('items__cheque__amount'),
        )
        return qs.select_related('company', 'bank_account_id', 'bank_account_id__bank')
    
    @admin.display(description='Cheques', ordering='_total_cheques')
    def total_cheques(self, obj):
        count = getattr(obj, '_total_cheques', None)
        if count is None:
            count = obj.items.count()
        return count
    
    @admin.display(description='Total Amount', ordering='_total_amount')
    def total_amount(self, obj):
        amount = getattr(obj, '_total_amount', None)
        if amount is None:
            amount = obj.items.aggregate(
                total=Sum('cheque__amount')
            )['total'] or Decimal('0.00')
        return format_html('<strong>{:,.3f}</strong>', amount or Decimal('0.00'))


# =============================================================================
# DEPOSIT SLIP ITEM ADMIN (Standalone - optional)
# =============================================================================

@admin.register(DepositSlipItem)
class DepositSlipItemAdmin(admin.ModelAdmin):
    """Standalone admin for DepositSlipItem - mainly for search/lookup."""
    
    list_display = (
        'deposit_slip',
        'cheque',
        'cheque_amount',
        'cheque_status',
    )
    
    list_filter = (
        'deposit_slip__company',
        'cheque__status',
    )
    
    search_fields = (
        'deposit_slip__slip_number',
        'cheque__cheque_number',
    )
    
    autocomplete_fields = ('deposit_slip', 'cheque')
    
    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'deposit_slip',
            'cheque',
        )
    
    @admin.display(description='Amount')
    def cheque_amount(self, obj):
        if obj.cheque:
            return format_html('{:,.3f}', obj.cheque.amount)
        return '-'
    
    @admin.display(description='Cheque Status')
    def cheque_status(self, obj):
        if obj.cheque:
            return obj.cheque.get_status_display()
        return '-'