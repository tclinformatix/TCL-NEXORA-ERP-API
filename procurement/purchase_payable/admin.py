from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse

from procurement.purchase_payable.models import (
    ProcurementAccountingConfig,
    PurchasePayableRecord,
    PurchasePayableLineItem,
)
from procurement.transaction_log.models import ProcurementTransactionLog

# ── colour maps ──────────────────────────────────────────────────────────────

_PAYABLE_COLOUR = {
    'OUTSTANDING':    ('#f59e0b', '#fff8e1'),
    'PARTIALLY_PAID': ('#3b82f6', '#e3f2fd'),
    'FULLY_PAID':     ('#10b981', '#e8f5e9'),
    'REVERSED':       ('#ef4444', '#fdecea'),
}

_TX_COLOUR = {
    'PO_APPROVED':    '#10b981',
    'PO_REJECTED':    '#ef4444',
    'CS_APPROVED':    '#10b981',
    'RFQ_PUBLISHED':  '#3b82f6',
}


def _status_badge(status, label, colour_map):
    fg, bg = colour_map.get(status, ('#6b7280', '#f3f4f6'))
    return format_html(
        '<span style="background:{};color:{};padding:2px 10px;border-radius:12px;'
        'font-size:11px;font-weight:600;">{}</span>',
        bg, fg, label,
    )


# ── ProcurementAccountingConfig ──────────────────────────────────────────────

@admin.register(ProcurementAccountingConfig)
class ProcurementAccountingConfigAdmin(admin.ModelAdmin):
    """
    One-per-company config: AP account + GRN journal.
    Required before any GRN can be approved.
    """
    list_display  = ['company_name', 'ap_account_display', 'grn_journal_display', 'updated_at']
    search_fields = ['company__company_name', 'default_ap_account__name', 'default_grn_journal__name']
    list_filter   = ['company']
    readonly_fields = ['created_at', 'updated_at']

    fieldsets = (
        ('Company', {'fields': ('company',)}),
        ('GL Configuration', {
            'fields': ('default_ap_account', 'default_grn_journal'),
            'description': (
                'default_ap_account — LIABILITY account credited on every GRN approval (Accounts Payable). '
                'default_grn_journal — PURCHASE category journal for auto-posted GRN entries.'
            ),
        }),
        ('Supplier Payables & Advances', {
            'fields': ('grni_ap_account', 'supplier_advance_account'),
            'description': (
                'grni_ap_account — the REAL Accounts Payable credited when a Vendor Bill posts. '
                'supplier_advance_account — ASSET debited when a supplier is paid before billing, '
                'credited when that advance is adjusted against a bill or refunded.'
            ),
        }),
        ('Audit', {'fields': ('created_at', 'updated_at'), 'classes': ('collapse',)}),
    )
    autocomplete_fields = ['company', 'default_ap_account', 'default_grn_journal',
                           'grni_ap_account', 'supplier_advance_account']

    @admin.display(description='Company', ordering='company__company_name')
    def company_name(self, obj):
        return obj.company.company_name

    @admin.display(description='AP Account')
    def ap_account_display(self, obj):
        if not obj.default_ap_account_id:
            return format_html('<span style="color:red;">⚠ Not set</span>')
        url = reverse('admin:accounting_account_change', args=[obj.default_ap_account_id])
        return format_html('<a href="{}">{}</a>', url, obj.default_ap_account.name)

    @admin.display(description='GRN Journal')
    def grn_journal_display(self, obj):
        if not obj.default_grn_journal_id:
            return format_html('<span style="color:orange;">Not set</span>')
        return obj.default_grn_journal.name


# ── PurchasePayableLineItem inline ────────────────────────────────────────────

class PurchasePayableLineItemInline(admin.TabularInline):
    model   = PurchasePayableLineItem
    extra   = 0
    can_delete = False
    fields  = [
        'line_no', 'item_display', 'accepted_quantity',
        'unit_cost', 'gross_amount', 'landed_cost', 'line_total',
    ]
    readonly_fields = [
        'line_no', 'item_display', 'accepted_quantity',
        'unit_cost', 'gross_amount', 'landed_cost', 'line_total',
    ]

    @admin.display(description='Item')
    def item_display(self, obj):
        return obj.item.name if obj.item_id else '—'

    def has_add_permission(self, request, obj=None):
        return False


# ── PurchasePayableRecord ─────────────────────────────────────────────────────

@admin.register(PurchasePayableRecord)
class PurchasePayableRecordAdmin(admin.ModelAdmin):
    """
    System-created payable records. Read-only by design — changes happen via
    GRN approval / payment processing, not manual edits.
    """
    list_display = [
        'grn_no', 'supplier_name', 'po_no_display',
        'status_badge', 'total_amount_base_display',
        'settled_amount', 'is_system_created', 'created_at',
    ]
    list_filter  = ['status', 'is_system_created', 'company', 'supplier']
    search_fields = [
        'grn__grn_no', 'purchase_order__po_no',
        'supplier__supplier_name', 'company__company_name',
    ]
    date_hierarchy  = 'created_at'
    list_per_page   = 50
    ordering        = ['-created_at']

    readonly_fields = [
        'id', 'company', 'grn', 'purchase_order', 'requisition', 'supplier',
        'gross_amount', 'tax_amount', 'landed_cost_amount', 'total_amount',
        'currency', 'exchange_rate', 'total_amount_base', 'settled_amount',
        'status', 'ap_journal_entry', 'ap_account', 'is_system_created',
        'created_at', 'last_updated_at', 'created_by', 'last_updated_by',
        'chain_summary',
    ]

    fieldsets = (
        ('Procurement Chain', {
            'fields': ('id', 'company', 'grn', 'purchase_order', 'requisition', 'supplier'),
        }),
        ('Chain Summary', {
            'fields': ('chain_summary',),
        }),
        ('Financial', {
            'fields': (
                'gross_amount', 'tax_amount', 'landed_cost_amount',
                'total_amount', 'currency', 'exchange_rate', 'total_amount_base',
                'settled_amount',
            ),
        }),
        ('Status & GL', {
            'fields': ('status', 'ap_journal_entry', 'ap_account', 'is_system_created'),
        }),
        ('Audit', {
            'fields': ('created_at', 'last_updated_at', 'created_by', 'last_updated_by'),
            'classes': ('collapse',),
        }),
    )
    inlines = [PurchasePayableLineItemInline]

    def has_add_permission(self, request):
        return False  # system-created only

    def has_change_permission(self, request, obj=None):
        return False  # immutable from admin

    @admin.display(description='GRN No')
    def grn_no(self, obj):
        if not obj.grn_id:
            return '—'
        url = reverse('admin:manage_material_recieve_goodsreceiptnote_change', args=[obj.grn_id])
        return format_html('<a href="{}">{}</a>', url, obj.grn.grn_no)

    @admin.display(description='Supplier', ordering='supplier__supplier_name')
    def supplier_name(self, obj):
        return obj.supplier.supplier_name if obj.supplier_id else '—'

    @admin.display(description='PO No')
    def po_no_display(self, obj):
        if not obj.purchase_order_id:
            return '—'
        url = reverse('admin:procurement_purchaseorder_change', args=[obj.purchase_order_id])
        return format_html('<a href="{}">{}</a>', url, obj.purchase_order.po_no)

    @admin.display(description='Status', ordering='status')
    def status_badge(self, obj):
        return _status_badge(obj.status, obj.get_status_display(), _PAYABLE_COLOUR)

    @admin.display(description='Total (Base)', ordering='total_amount_base')
    def total_amount_base_display(self, obj):
        return format_html('<strong>{}</strong>', obj.total_amount_base)

    def chain_summary(self, obj):
        req_no = '—'
        if obj.requisition_id:
            try:
                req_no = obj.requisition.requisition_no.requisition_no
            except Exception:
                req_no = str(obj.requisition_id)
        return format_html(
            '<table style="border-collapse:collapse;width:100%">'
            '<tr><td style="padding:4px 8px;"><b>Requisition</b></td><td>{}</td></tr>'
            '<tr style="background:#f9f9f9"><td style="padding:4px 8px;"><b>PO</b></td><td>{}</td></tr>'
            '<tr><td style="padding:4px 8px;"><b>GRN</b></td><td>{}</td></tr>'
            '<tr style="background:#f9f9f9"><td style="padding:4px 8px;"><b>Supplier</b></td><td>{}</td></tr>'
            '</table>',
            req_no,
            obj.purchase_order.po_no if obj.purchase_order_id else '—',
            obj.grn.grn_no if obj.grn_id else '—',
            obj.supplier.supplier_name if obj.supplier_id else '—',
        )
    chain_summary.short_description = 'Procurement Chain'


# ── ProcurementTransactionLog ─────────────────────────────────────────────────

@admin.register(ProcurementTransactionLog)
class ProcurementTransactionLogAdmin(admin.ModelAdmin):
    """Append-only audit trail for all procurement events."""
    list_display  = [
        'transaction_type_badge', 'description_short',
        'po_no_display', 'rfq_display',
        'actor', 'performed_at', 'ip_address',
    ]
    list_filter   = ['transaction_type', 'performed_at']
    search_fields = [
        'description',
        'purchase_order__po_no',
        'rfq__rfq_no',
        'performed_by__employee_full_name',
    ]
    date_hierarchy = 'performed_at'
    list_per_page  = 100
    ordering       = ['-performed_at']

    readonly_fields = [
        'id', 'transaction_type', 'description',
        'raised_for_po', 'rfq', 'supplier_quotation',
        'comparison', 'purchase_order',
        'performed_by', 'performed_at', 'metadata', 'ip_address',
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description='Event', ordering='transaction_type')
    def transaction_type_badge(self, obj):
        colour = _TX_COLOUR.get(obj.transaction_type, '#6b7280')
        return format_html(
            '<span style="color:{};font-weight:600;">{}</span>',
            colour, obj.get_transaction_type_display(),
        )

    @admin.display(description='Description')
    def description_short(self, obj):
        text = obj.description or ''
        return text[:80] + ('…' if len(text) > 80 else '')

    @admin.display(description='PO')
    def po_no_display(self, obj):
        if not obj.purchase_order_id:
            return '—'
        return obj.purchase_order.po_no

    @admin.display(description='RFQ')
    def rfq_display(self, obj):
        if not obj.rfq_id:
            return '—'
        return str(obj.rfq_id)[:8] + '…'

    @admin.display(description='Actor', ordering='performed_by__employee_full_name')
    def actor(self, obj):
        if not obj.performed_by_id:
            return 'System'
        return obj.performed_by.employee_full_name or obj.performed_by.employee_id
