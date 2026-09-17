from django.contrib import admin
from django.http import JsonResponse
from django.urls import path,reverse
from django.utils.html import format_html, format_html_join

from procurement.purchase_order.models import (
    PurchaseOrder,
    PurchaseOrderAdjustment,
    PurchaseOrderLineItems,
    RequisitionRaisedForPO,
)
from requisition_management.models import RequisitionLineItem
from system_manager.signatory_layer.models import ERPSignatoryApproval

STATUS_COLOUR = {
    'PENDING':     '#f59e0b',
    'RFQ':         '#3b82f6',
    'PO_CREATED':  '#8b5cf6',
    'PO_APPROVED': '#10b981',
    'CANCELLED':   '#ef4444',
}

PO_STATUS_COLOUR = {
    'DRAFT':              '#6b7280',
    'PENDING_APPROVAL':   '#f59e0b',
    'REJECTED':           '#ef4444',
    'APPROVED':           '#10b981',
    'SENT_TO_VENDOR':     '#3b82f6',
    'PARTIALLY_RECEIVED': '#f97316',
    'FULLY_RECEIVED':     '#14b8a6',
    'PARTIALLY_BILLED':   '#8b5cf6',
    'FULLY_BILLED':       '#6366f1',
    'CANCELLED':          '#ef4444',
    'CLOSED':             '#374151',
}


@admin.register(RequisitionRaisedForPO)
class RequisitionRaisedForPOAdmin(admin.ModelAdmin):

    change_form_template = (
        'admin/procurement/purchase_order/requisitionraisedforpo/change_form.html'
    )

    class Media:
        js = ('admin/js/requisition_line_items_filter.js',)

    # ── AJAX endpoint ─────────────────────────────────────────────────────────

    def get_urls(self):
        from django.views.decorators.csrf import csrf_exempt
        custom = [
            path(
                'get-requisition-line-items/',
                self.admin_site.admin_view(
                    csrf_exempt(self._get_line_items_ajax)   # ← add csrf_exempt
                ),
                name='raised_for_po_get_line_items',
            ),
        ]
        return custom + super().get_urls()

    def _get_line_items_ajax(self, request):
        """Return JSON list of line items for a given requisition ID."""
        requisition_id = request.GET.get('requisition_id', '').strip()
        if not requisition_id:
            return JsonResponse({'items': []})

        items = (
            RequisitionLineItem.objects
            .filter(requisition__id=requisition_id)
            .select_related('requisition_item', 'unit')
            .order_by('line_no')
        )
        data = [
            {
                'id': str(item.id),
                'text': (
                    f"Line {item.line_no}: "
                    f"{item.requisition_item.name if item.requisition_item else '—'}"
                    f" — Qty: {item.requisition_quantity}"
                    f" {item.unit.symbol if item.unit else ''}"
                    f" | {item.get_order_status_display()}"
                ),
            }
            for item in items
        ]
        return JsonResponse({'items': data})

    # ── List view ─────────────────────────────────────────────────────────────

    list_display = [
        'id',
        'requisition_link',
        'project_name',
        'status_badge',
        'line_items_count',
        'created_by_display',
        'created_at',
        'last_updated_at',
    ]
    list_display_links = ['id', 'requisition_link']
    list_filter = ['status', 'created_at', 'last_updated_at']
    search_fields = [
        'requisition_no__requisition_no',
        'created_by__employee_full_name',
        'last_updated_by__employee_full_name',
        'remarks',
    ]
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 25

    # ── Form ──────────────────────────────────────────────────────────────────

    readonly_fields = [
        'id',
        'created_at',
        'last_updated_at',
        'created_by',
        'last_updated_by',
        'requisition_detail_panel',
        'line_items_summary',
    ]

    fieldsets = (
        ('Requisition', {
            'fields': ('requisition_no', 'requisition_detail_panel'),
            'description': (
                'Select a requisition using the lookup icon. '
                'Available line items will load automatically.'
            ),
        }),
        ('Status & Remarks', {
            'fields': ('status', 'remarks'),
        }),
        ('Line Items', {
            'fields': ('requisition_line_items', 'line_items_summary'),
        }),
        ('Audit', {
            'fields': (
                'id',
                'created_by', 'created_at',
                'last_updated_by', 'last_updated_at',
            ),
            'classes': ('collapse',),
        }),
    )

    filter_horizontal = ['requisition_line_items']
    raw_id_fields = ['requisition_no']
    
    def changeform_view(self, request, object_id=None, form_url='', extra_context=None):
        extra_context = extra_context or {}
        extra_context['line_items_ajax_url'] = reverse(
            'admin:raised_for_po_get_line_items'
        )
        return super().changeform_view(request, object_id, form_url, extra_context)

    # ── M2M queryset scoping ──────────────────────────────────────────────────

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        """
        Scope the requisition_line_items queryset to the selected requisition so
        that Django's form validation accepts the choices the user made via AJAX.

        On POST (add or change submit): read requisition_no from POST data.
        On GET (change page):           read from the existing instance.
        On GET (add page):              empty queryset; JS fills the widget.
        """
        if db_field.name == 'requisition_line_items':
            requisition_id = None

            if request.method == 'POST':
                requisition_id = request.POST.get('requisition_no', '').strip() or None
            else:
                object_id = request.resolver_match.kwargs.get('object_id')
                if object_id:
                    try:
                        instance = RequisitionRaisedForPO.objects.get(pk=object_id)
                        requisition_id = instance.requisition_no_id
                    except RequisitionRaisedForPO.DoesNotExist:
                        pass

            if requisition_id:
                kwargs['queryset'] = (
                    RequisitionLineItem.objects
                    .filter(requisition_id=requisition_id)
                    .select_related('requisition_item', 'unit')
                    .order_by('line_no')
                )
            else:
                kwargs['queryset'] = RequisitionLineItem.objects.none()

        return super().formfield_for_manytomany(db_field, request, **kwargs)

    # ── Custom display columns ─────────────────────────────────────────────────

    @admin.display(description='Requisition No', ordering='requisition_no__requisition_no')
    def requisition_link(self, obj):
        req = obj.requisition_no
        if not req:
            return '—'
        return format_html(
            '<a href="/admin/requisition_management/requisition/{}/change/">{}</a>',
            req.pk,
            req.requisition_no,
        )

    @admin.display(description='Project', ordering='requisition_no__project__project_name')
    def project_name(self, obj):
        try:
            return obj.requisition_no.project.project_name
        except Exception:
            return '—'

    @admin.display(description='Status')
    def status_badge(self, obj):
        colour = STATUS_COLOUR.get(obj.status, '#6b7280')
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;'
            'border-radius:4px;font-size:11px;font-weight:600;">{}</span>',
            colour,
            obj.get_status_display(),
        )

    @admin.display(description='Line Items')
    def line_items_count(self, obj):
        count = obj.requisition_line_items.count()
        return format_html('<strong>{}</strong>', count)

    @admin.display(description='Created By')
    def created_by_display(self, obj):
        if obj.created_by:
            return obj.created_by.employee_full_name
        return '—'

    # ── Readonly detail panels ─────────────────────────────────────────────────

    @admin.display(description='Requisition Details')
    def requisition_detail_panel(self, obj):
        req = obj.requisition_no
        if not req:
            return '—'
        return format_html(
            '<table style="border-collapse:collapse;font-size:13px;">'
            '<tr><td style="padding:3px 12px 3px 0;color:#6b7280;">No.</td>'
            '<td><strong>{}</strong></td></tr>'
            '<tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Project</td>'
            '<td>{}</td></tr>'
            '<tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Status</td>'
            '<td>{}</td></tr>'
            '<tr><td style="padding:3px 12px 3px 0;color:#6b7280;">Total Amount</td>'
            '<td>{}</td></tr>'
            '</table>',
            req.requisition_no,
            req.project.project_name if req.project else '—',
            req.get_requisition_status_display(),
            req.total_amount,
        )

    @admin.display(description='Selected Line Items Summary')
    def line_items_summary(self, obj):
        items = obj.requisition_line_items.select_related('requisition_item', 'unit').all()
        if not items.exists():
            return 'No line items selected.'
        rows = format_html_join(
            '',
            '<tr>'
            '<td style="padding:4px 12px 4px 0;">{}</td>'
            '<td style="padding:4px 12px 4px 0;">{}</td>'
            '<td style="padding:4px 12px 4px 0;text-align:right;">{}</td>'
            '<td style="padding:4px 0;text-align:right;">{}</td>'
            '</tr>',
            (
                (
                    li.line_no,
                    li.requisition_item.name if li.requisition_item else '—',
                    li.requisition_quantity,
                    li.get_order_status_display(),
                )
                for li in items
            ),
        )
        return format_html(
            '<table style="border-collapse:collapse;font-size:13px;">'
            '<thead><tr style="color:#6b7280;">'
            '<th style="padding:4px 12px 4px 0;text-align:left;">Line</th>'
            '<th style="padding:4px 12px 4px 0;text-align:left;">Item</th>'
            '<th style="padding:4px 12px 4px 0;text-align:right;">Qty</th>'
            '<th style="padding:4px 0;text-align:right;">Order Status</th>'
            '</tr></thead>'
            '<tbody>{}</tbody>'
            '</table>',
            rows,
        )

    # ── Admin actions ──────────────────────────────────────────────────────────

    actions = ['action_cancel']

    @admin.action(description='Cancel selected records (PENDING only)')
    def action_cancel(self, request, queryset):
        pending = queryset.filter(status='PENDING')
        updated = pending.update(status='CANCELLED')
        non_pending = queryset.exclude(status='PENDING').count()
        if updated:
            self.message_user(request, f"{updated} record(s) cancelled.")
        if non_pending:
            self.message_user(
                request,
                f"{non_pending} record(s) skipped — only PENDING records can be cancelled.",
                level='WARNING',
            )


# ── Purchase Order ─────────────────────────────────────────────────────────────

class PurchaseOrderLineItemInline(admin.TabularInline):
    model = PurchaseOrderLineItems
    extra = 0
    min_num = 0
    fields = [
        'line_no',
        'item',
        'description',
        'ordered_quantity',
        'order_unit',
        'unit_price',
        'vat_tax_code',
        'value_added_tax_percentage',
        'value_added_tax_amount',
        'ait_tax_code',
        'advance_income_tax_percentage',
        'advance_income_tax_amount',
        'discount_amount',
        'line_total',
        'received_quantity',
        'billed_quantity',
        'tagged_requisition_line',
        'source_comparison_award',
    ]
    readonly_fields = [
        'line_no',
        'value_added_tax_amount',
        'advance_income_tax_amount',
        'line_total',
        'received_quantity',
        'billed_quantity',
    ]
    autocomplete_fields = ['item']
    raw_id_fields = ['tagged_requisition_line', 'source_comparison_award', 'order_unit',
                     'vat_tax_code', 'ait_tax_code']
    show_change_link = True

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('item', 'order_unit', 'vat_tax_code', 'ait_tax_code')
        )


class PurchaseOrderAdjustmentInline(admin.TabularInline):
    """
    Read-only: adjustments feed grand_total, which only the PO API recalculates. Editing them
    here would leave the stored totals stale.
    """
    model = PurchaseOrderAdjustment
    extra = 0
    fields = ['sequence', 'name', 'direction', 'amount', 'created_by', 'created_at']
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):

    inlines = [PurchaseOrderLineItemInline, PurchaseOrderAdjustmentInline]

    # ── List view ─────────────────────────────────────────────────────────────

    list_display = [
        'company',
        'po_no',
        'supplier_display',
        'requisition_link',
        'status_badge',
        'grand_total_display',
        'expected_delivery_date',
        'purchaser_display',
        'created_at',
        'po_creation_mode'
    ]
    list_display_links = ['po_no']
    list_filter = ['status', 'purchase_currency', 'created_at', 'expected_delivery_date']
    search_fields = [
        'po_no',
        'supplier__supplier_name',
        'purchaser__employee_full_name',
        'requisition__requisition_no__requisition_no',
        'remarks',
    ]
    ordering = ['-created_at']
    date_hierarchy = 'created_at'
    list_per_page = 25

    # ── Form ──────────────────────────────────────────────────────────────────

    readonly_fields = [
        'id',
        'po_no',
        'subtotal',
        'value_added_tax_amount',
        'advance_income_tax_amount',
        'grand_total',
        'created_at',
        'created_by',
        'last_updated_at',
        'last_updated_by',
        'approved_at',
        'approved_by',
        'po_creation_mode'
    ]

    fieldsets = (
        ('Purchase Order', {
            'fields': ('id', 'po_no', 'requisition', 'source_rfq', 'status','po_creation_mode'),
        }),
        ('Supplier & Terms', {
            'fields': ('supplier', 'terms_and_conditions', 'purchaser'),
        }),
        ('Currency & Exchange', {
            'fields': ('purchase_currency', 'exchange_rate', 'exchange_currency'),
        }),
        ('Financials', {
            'fields': (
                'subtotal',
                'default_value_added_tax_percentage', 'value_added_tax_amount',
                'default_advance_income_tax_percentage', 'advance_income_tax_amount',
                'discount_amount',
                'grand_total',
            ),
        }),
        ('Delivery', {
            'fields': (
                'expected_delivery_date',
                'delivery_address',
                'delivery_contact_person',
                'delivery_contact_person_contact_no',
            ),
        }),
        ('Remarks', {
            'fields': ('remarks',),
        }),
        ('Approval', {
            'fields': ('approved_by', 'approved_at'),
            'classes': ('collapse',),
        }),
        ('Audit', {
            'fields': (
                'created_by', 'created_at',
                'last_updated_by', 'last_updated_at',
            ),
            'classes': ('collapse',),
        }),
    )

    raw_id_fields = ['requisition', 'source_rfq', 'supplier', 'purchaser',
                     'delivery_contact_person', 'approved_by']

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related(
                'supplier',
                'purchaser',
                'purchase_currency',
                'exchange_currency',
                'terms_and_conditions',
                'delivery_contact_person',
                'created_by',
                'last_updated_by',
                'approved_by',
                'requisition__requisition_no',
                'source_rfq',
            )
        )

    # ── Custom display columns ─────────────────────────────────────────────────

    @admin.display(description='Supplier', ordering='supplier__supplier_name')
    def supplier_display(self, obj):
        if obj.supplier:
            return obj.supplier.supplier_name
        return format_html('<span style="color:#9ca3af;font-style:italic;">Not assigned</span>')

    @admin.display(description='Requisition', ordering='requisition__requisition_no__requisition_no')
    def requisition_link(self, obj):
        req_raised = obj.requisition
        if not req_raised:
            return '—'
        req = req_raised.requisition_no
        if not req:
            return str(req_raised.pk)
        url = reverse(
            'admin:procurement_requisitionraisedforpo_change',
            args=[req_raised.pk],
        )
        return format_html('<a href="{}">{}</a>', url, req.requisition_no)

    @admin.display(description='Status')
    def status_badge(self, obj):
        colour = PO_STATUS_COLOUR.get(obj.status, '#6b7280')
        return format_html(
            '<span style="background:{};color:#fff;padding:2px 8px;'
            'border-radius:4px;font-size:11px;font-weight:600;">{}</span>',
            colour,
            obj.get_status_display(),
        )

    @admin.display(description='Grand Total', ordering='grand_total')
    def grand_total_display(self, obj):
        currency = obj.purchase_currency.code if obj.purchase_currency_id else ''
        return format_html(
            '<strong>{} {}</strong>',
            currency,
            f'{obj.grand_total:,.3f}',
        )

    @admin.display(description='Purchaser', ordering='purchaser__employee_full_name')
    def purchaser_display(self, obj):
        if obj.purchaser:
            return obj.purchaser.employee_full_name
        return '—'

    # ── Admin actions ──────────────────────────────────────────────────────────

    actions = ['action_cancel']

    @admin.action(description='Cancel selected POs (DRAFT / PENDING_APPROVAL only)')
    def action_cancel(self, request, queryset):
        cancellable = queryset.filter(status__in=['DRAFT', 'PENDING_APPROVAL'])
        updated = cancellable.update(status='CANCELLED')
        skipped = queryset.exclude(status__in=['DRAFT', 'PENDING_APPROVAL']).count()
        if updated:
            self.message_user(request, f"{updated} PO(s) cancelled.")
        if skipped:
            self.message_user(
                request,
                f"{skipped} PO(s) skipped — only DRAFT or PENDING_APPROVAL POs can be cancelled.",
                level='WARNING',
            )

    def delete_model(self, request, obj):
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


# ── Purchase Order Line Item (standalone) ──────────────────────────────────────

@admin.register(PurchaseOrderLineItems)
class PurchaseOrderLineItemsAdmin(admin.ModelAdmin):

    # ── List view ─────────────────────────────────────────────────────────────

    list_display = [
        'line_no',
        'po_link',
        'item_display',
        'ordered_quantity',
        'order_unit',
        'unit_price',
        'line_total',
        'received_quantity',
        'billed_quantity',
    ]
    list_display_links = ['line_no', 'po_link']
    list_filter = ['order_unit', 'vat_tax_code', 'ait_tax_code', 'created_at']
    search_fields = [
        'purchase_order__po_no',
        'item__name',
        'description',
    ]
    ordering = ['purchase_order', 'line_no']
    list_per_page = 50

    # ── Form ──────────────────────────────────────────────────────────────────

    readonly_fields = [
        'line_no',
        'value_added_tax_amount',
        'advance_income_tax_amount',
        'line_total',
        'received_quantity',
        'billed_quantity',
        'created_at',
        'created_by',
        'last_updated_at',
        'last_updated_by',
    ]

    fieldsets = (
        ('Purchase Order', {
            'fields': ('purchase_order', 'line_no', 'tagged_requisition_line', 'source_comparison_award'),
        }),
        ('Item', {
            'fields': ('item', 'description'),
        }),
        ('Quantity & Pricing', {
            'fields': ('ordered_quantity', 'order_unit', 'unit_price'),
        }),
        ('Taxes & Discounts', {
            'fields': (
                'vat_tax_code', 'value_added_tax_percentage', 'value_added_tax_amount',
                'ait_tax_code', 'advance_income_tax_percentage', 'advance_income_tax_amount',
                'discount_amount',
            ),
        }),
        ('Totals & Fulfillment', {
            'fields': ('line_total', 'received_quantity', 'billed_quantity'),
        }),
        ('Audit', {
            'fields': (
                'created_by', 'created_at',
                'last_updated_by', 'last_updated_at',
            ),
            'classes': ('collapse',),
        }),
    )

    raw_id_fields = ['purchase_order', 'tagged_requisition_line', 'source_comparison_award']
    autocomplete_fields = ['item']

    def get_queryset(self, request):
        return (
            super().get_queryset(request)
            .select_related('purchase_order', 'item', 'order_unit', 'vat_tax_code', 'ait_tax_code')
        )

    # ── Custom display columns ─────────────────────────────────────────────────

    @admin.display(description='Purchase Order', ordering='purchase_order__po_no')
    def po_link(self, obj):
        po = obj.purchase_order
        if not po:
            return '—'
        url = reverse('admin:procurement_purchaseorder_change', args=[po.pk])
        return format_html('<a href="{}">{}</a>', url, po.po_no)

    @admin.display(description='Item', ordering='item__name')
    def item_display(self, obj):
        if obj.item:
            return obj.item.name
        return '—'
