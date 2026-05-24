from django.contrib import admin
from django.http import JsonResponse
from django.urls import path,reverse
from django.utils.html import format_html, format_html_join

from procurement.purchase_order.models import RequisitionRaisedForPO
from requisition_management.models import RequisitionLineItem


STATUS_COLOUR = {
    'PENDING':     '#f59e0b',
    'RFQ':         '#3b82f6',
    'PO_CREATED':  '#8b5cf6',
    'PO_APPROVED': '#10b981',
    'CANCELLED':   '#ef4444',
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
