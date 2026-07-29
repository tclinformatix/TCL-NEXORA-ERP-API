from django.contrib import admin
from django.utils.html import format_html

from inventory_management.gl_reconciliation.models import (
    MATERIALITY, InventoryControlAccount, InventoryGLReconciliation,
    InventoryReconciliationAction, InventoryReconciliationLine,
)


@admin.register(InventoryControlAccount)
class InventoryControlAccountAdmin(admin.ModelAdmin):
    list_display = ['account_code', 'account_name', 'company', 'is_active', 'auto_registered']
    list_filter = ['company', 'is_active', 'auto_registered']
    search_fields = ['account__code', 'account__name', 'company__company_name']
    autocomplete_fields = ['account']

    @admin.display(description='Code', ordering='account__code')
    def account_code(self, obj):
        return getattr(obj.account, 'code', '—')

    @admin.display(description='Account', ordering='account__name')
    def account_name(self, obj):
        return getattr(obj.account, 'name', '—')


class InventoryReconciliationLineInline(admin.TabularInline):
    model = InventoryReconciliationLine
    extra = 0
    can_delete = False
    fields = ['bucket', 'description', 'amount', 'reference', 'document_date', 'is_explained']
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


class InventoryReconciliationActionInline(admin.TabularInline):
    model = InventoryReconciliationAction
    extra = 0
    fields = ['document_type', 'document_reference', 'amount', 'notes', 'created_at']
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(InventoryGLReconciliation)
class InventoryGLReconciliationAdmin(admin.ModelAdmin):
    """
    Read-only. A reconciliation is only ever produced by the service — hand-editing the
    frozen figures would defeat the whole point of storing them.
    """
    list_display = [
        'reconciliation_no', 'company', 'period', 'as_of_date', 'status',
        'gross_variance_display', 'residual_display', 'drift_display', 'last_run_at',
    ]
    list_filter = ['company', 'status', 'as_of_date']
    search_fields = ['reconciliation_no', 'period__name', 'company__company_name']
    date_hierarchy = 'as_of_date'
    inlines = [InventoryReconciliationLineInline, InventoryReconciliationActionInline]

    readonly_fields = [
        'reconciliation_no', 'company', 'period', 'as_of_date', 'status',
        'ledger_value', 'balance_value', 'gl_value', 'gross_variance',
        'explained_total', 'residual_variance', 'subledger_drift', 'last_run_at',
        'override_reason', 'approved_by', 'approved_at', 'closed_by', 'closed_at',
        'rejected_by', 'rejected_at', 'rejection_reason', 'reopened_at', 'reopen_reason',
        'created_by', 'created_at', 'last_updated_by', 'last_updated_at', 'remarks',
    ]

    fieldsets = (
        ('Document', {'fields': ('reconciliation_no', 'company', 'period', 'as_of_date', 'status')}),
        ('Three-way tie-out', {
            'fields': ('ledger_value', 'balance_value', 'gl_value', 'subledger_drift'),
        }),
        ('Variance', {
            'fields': ('gross_variance', 'explained_total', 'residual_variance', 'override_reason'),
        }),
        ('Sign-off', {
            'fields': ('approved_by', 'approved_at', 'closed_by', 'closed_at',
                       'rejected_by', 'rejected_at', 'rejection_reason',
                       'reopened_at', 'reopen_reason'),
        }),
        ('Audit', {
            'fields': ('remarks', 'last_run_at', 'created_by', 'created_at',
                       'last_updated_by', 'last_updated_at'),
            'classes': ('collapse',),
        }),
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @staticmethod
    def _money(value, warn_when_nonzero=True):
        colour = '#6b7280'
        if warn_when_nonzero and value is not None and abs(value) >= MATERIALITY:
            colour = '#ef4444'
        return format_html('<strong style="color:{};">{}</strong>', colour, value)

    @admin.display(description='Gross variance', ordering='gross_variance')
    def gross_variance_display(self, obj):
        return self._money(obj.gross_variance, warn_when_nonzero=False)

    @admin.display(description='Residual', ordering='residual_variance')
    def residual_display(self, obj):
        return self._money(obj.residual_variance)

    @admin.display(description='Subledger drift', ordering='subledger_drift')
    def drift_display(self, obj):
        return self._money(obj.subledger_drift)
