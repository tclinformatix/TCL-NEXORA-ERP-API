from django.contrib import admin

import procurement.purchase_order.admin      # RequisitionRaisedForPO, PurchaseOrder, PurchaseOrderLineItems
import procurement.purchase_payable.admin    # ProcurementAccountingConfig, PurchasePayableRecord, ProcurementTransactionLog
import procurement.purchase_debit_note.admin # ProcurementDebitNote, ProcurementDebitNoteLineItem
from procurement.terms_and_conditions.models import TermsandConditions
from .models import (
    RequestForQuotation,
    RFQLineItem,
    SupplierQuotation,
    SupplierQuotationLineItems,
    SupplierQuotationComparison,
    ComparisonLineAward,
)

@admin.register(TermsandConditions)
class TermsandConditionsAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'title',
        'company',
        'is_active',
        'created_by',
        'created_at',
        'updated_at',
    )

    list_filter = (
        'is_active',
        'company',
        'created_at',
    )

    search_fields = (
        'title',
        'terms_and_conditions',
        'for_supplier__supplier_name',
    )

    filter_horizontal = (
        'for_supplier',
    )

    readonly_fields = (
        'created_at',
    )

    autocomplete_fields = (
        'company',
        'created_by',
        'updated_by',
    )

    date_hierarchy = 'created_at'

    fieldsets = (
        (
            'Basic Information',
            {
                'fields': (
                    'company',
                    'title',
                    'terms_and_conditions',
                    'is_active',
                )
            }
        ),
        (
            'Supplier Assignment',
            {
                'fields': (
                    'for_supplier',
                )
            }
        ),
        (
            'Audit Information',
            {
                'fields': (
                    'created_by',
                    'created_at',
                    'updated_by',
                    'updated_at',
                )
            }
        ),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related(
            'for_supplier'
        ).select_related(
            'company',
            'created_by',
            'updated_by'
        )


@admin.register(RFQLineItem)
class RFQLineItemAdmin(admin.ModelAdmin):
    search_fields = ('rfq__rfq_no',)
    list_display = ('__str__', 'rfq', 'line_no')


@admin.register(SupplierQuotationLineItems)
class SupplierQuotationLineItemsAdmin(admin.ModelAdmin):
    search_fields = (
        'supplier_quotation__quotation_no',
        'supplier_quotation__rfq__rfq_no'
    )

    list_display = (
        'id',
        'supplier_quotation',
        'line_no',
        'unit_price',
        'line_total',
    )

    autocomplete_fields = (
        'supplier_quotation',
        'rfq_line_item',
        'tagged_requisition_line',
        'tagged_po_line',
    )

    list_select_related = (
        'supplier_quotation',
        'supplier_quotation__rfq',
        'rfq_line_item',
    )


class RFQLineItemInline(admin.TabularInline):
    model = RFQLineItem
    extra = 0
    readonly_fields = ('line_no', 'item', 'source_quantity')
    fields = (
        'line_no', 'tagged_requisition_line', 'tagged_po_line',
        'quantity', 'description',
    )
    autocomplete_fields = ('tagged_requisition_line', 'tagged_po_line')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'tagged_requisition_line__requisition_item',
            'tagged_po_line__item',
        )


@admin.register(RequestForQuotation)
class RequestForQuotationAdmin(admin.ModelAdmin):
    list_display = ('rfq_no', 'status', 'deadline', 'created_by', 'created_at')
    list_filter = ('status', 'deadline', 'created_at')
    search_fields = ('rfq_no',)
    readonly_fields = ('id', 'rfq_no', 'created_at', 'last_updated_at')
    autocomplete_fields = ('selected_suppliers', 'raised_requisition_for_po', 'po', 'terms_and_conditions', 'created_by', 'last_updated_by')
    inlines = [RFQLineItemInline]
    fieldsets = (
        (None, {
            'fields': ('id', 'rfq_no', 'status'),
        }),
        ('Source', {
            'fields': ('raised_requisition_for_po', 'po'),
        }),
        ('Details', {
            'fields': (
                'selected_suppliers', 'deadline', 'item_required_delivery_date',
                'delivery_location', 'terms_and_conditions', 'notes',
            ),
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'last_updated_by', 'last_updated_at'),
        }),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'raised_requisition_for_po',
            'po',
            'created_by',
            'last_updated_by',
        ).prefetch_related('selected_suppliers')


class SupplierQuotationLineItemsInline(admin.TabularInline):
    model = SupplierQuotationLineItems
    extra = 0
    readonly_fields = (
        'line_no',
        'source_quantity',
        'value_added_tax_amount',
        'advance_income_tax_amount',
        'line_total'
    )

    fields = (
        'line_no',
        'rfq_line_item',
        'unit_price',
        'value_added_tax_percentage',
        'value_added_tax_amount',
        'advance_income_tax_percentage',
        'advance_income_tax_amount',
        'discount_amount',
        'line_total',
        'notes',
    )

    autocomplete_fields = ('rfq_line_item',)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related('rfq_line_item')
        )


@admin.register(SupplierQuotation)
class SupplierQuotationAdmin(admin.ModelAdmin):
    list_display = ('quotation_no', 'rfq', 'supplier', 'quotation_status', 'grand_total', 'created_at')
    list_filter = ('quotation_status', 'quotation_date', 'validity_date', 'created_at')
    search_fields = ('quotation_no', 'rfq__rfq_no', 'supplier__supplier_name')
    readonly_fields = (
        'id', 'quotation_no', 'subtotal', 'value_added_tax_amount',
        'advance_income_tax_amount', 'discount_amount', 'grand_total',
        'submitted_at', 'created_at', 'last_updated_at',
    )
    autocomplete_fields = ('rfq', 'supplier', 'quotation_currency', 'terms_and_conditions', 'submitted_by', 'created_by', 'last_updated_by')
    inlines = [SupplierQuotationLineItemsInline]
    fieldsets = (
        (None, {
            'fields': ('id', 'quotation_no', 'rfq', 'supplier', 'quotation_status'),
        }),
        ('Dates', {
            'fields': ('quotation_date', 'validity_date', 'proposed_delivery_date', 'delivery_terms'),
        }),
        ('Currency', {
            'fields': ('quotation_currency', 'exchange_rate'),
        }),
        ('Payment', {
            'fields': ('payment_terms',),
        }),
        ('Financials', {
            'fields': (
                'subtotal',
                'value_added_tax_percentage', 'value_added_tax_amount',
                'advance_income_tax_percentage', 'advance_income_tax_amount',
                'discount_amount', 'grand_total',
            ),
        }),
        ('Terms & Notes', {
            'fields': ('terms_and_conditions', 'notes'),
        }),
        ('Submission', {
            'fields': ('submitted_at', 'submitted_by'),
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'last_updated_by', 'last_updated_at'),
        }),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'rfq', 'supplier', 'quotation_currency', 'created_by', 'last_updated_by',
        )


class ComparisonLineAwardInline(admin.TabularInline):
    model = ComparisonLineAward
    extra = 0
    readonly_fields = ('created_at', 'last_updated_at', 'awarded_supplier')
    fields = ('rfq_line_item', 'awarded_quotation_line', 'award_notes', 'created_by', 'last_updated_by')
    autocomplete_fields = ('rfq_line_item', 'awarded_quotation_line', 'created_by', 'last_updated_by')

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'rfq_line_item',
            'awarded_quotation_line__supplier_quotation__supplier',
            'created_by',
            'last_updated_by',
        )


@admin.register(SupplierQuotationComparison)
class SupplierQuotationComparisonAdmin(admin.ModelAdmin):
    list_display = ('comparison_no', 'rfq', 'comparison_status', 'created_by', 'created_at')
    list_filter = ('comparison_status', 'created_at')
    search_fields = ('comparison_no', 'rfq__rfq_no')
    readonly_fields = (
        'id', 'comparison_no', 'approved_at', 'rejected_at',
        'created_at', 'last_updated_at',
    )
    autocomplete_fields = ('rfq', 'compared_quotations', 'approved_by', 'rejected_by', 'created_by', 'last_updated_by')
    inlines = [ComparisonLineAwardInline]
    fieldsets = (
        (None, {
            'fields': ('id', 'comparison_no', 'rfq', 'comparison_status'),
        }),
        ('Quotations', {
            'fields': ('compared_quotations', 'recommendation_notes'),
        }),
        ('Approval', {
            'fields': ('approved_at', 'approved_by'),
        }),
        ('Rejection', {
            'fields': ('rejected_at', 'rejected_by', 'rejection_reason'),
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'last_updated_by', 'last_updated_at'),
        }),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'rfq', 'created_by', 'last_updated_by', 'approved_by', 'rejected_by',
        ).prefetch_related('compared_quotations__supplier')


@admin.register(ComparisonLineAward)
class ComparisonLineAwardAdmin(admin.ModelAdmin):
    list_display = ('__str__', 'comparison', 'rfq_line_item', 'awarded_supplier', 'created_at')
    list_filter = ('created_at',)
    search_fields = ('comparison__comparison_no',)
    readonly_fields = ('awarded_supplier', 'created_at', 'last_updated_at')
    autocomplete_fields = ('comparison', 'rfq_line_item', 'awarded_quotation_line', 'created_by', 'last_updated_by')
    fieldsets = (
        (None, {
            'fields': ('comparison', 'rfq_line_item', 'awarded_quotation_line', 'award_notes'),
        }),
        ('Audit', {
            'fields': ('created_by', 'created_at', 'last_updated_by', 'last_updated_at'),
        }),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).select_related(
            'comparison',
            'rfq_line_item',
            'awarded_quotation_line__supplier_quotation__supplier',
            'created_by',
        )
