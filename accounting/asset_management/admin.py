from django.contrib import admin
from .models import (
    AssetCategoryGLConfig,
    AssetDepreciationBook, AssetDepreciationSchedule,
    AssetAcquisition, AssetDisposal,
    AssetRevaluation, AssetImpairment,
    AssetTransfer, AssetDepreciationRevision,
)


@admin.register(AssetCategoryGLConfig)
class AssetCategoryGLConfigAdmin(admin.ModelAdmin):
    list_display  = ['category', 'asset_account', 'accumulated_depreciation_account', 'depreciation_expense_account']
    search_fields = ['category__name', 'category__code_prefix']
    raw_id_fields = [
        'category',
        'asset_account', 'accumulated_depreciation_account',
        'depreciation_expense_account', 'impairment_loss_account',
        'gain_on_disposal_account', 'loss_on_disposal_account',
        'revaluation_surplus_account',
    ]


class AssetDepreciationScheduleInline(admin.TabularInline):
    model           = AssetDepreciationSchedule
    extra           = 0
    fields          = ['sequence_no', 'period_start_date', 'period_end_date', 'opening_book_value', 'depreciation_amount', 'closing_book_value', 'is_posted']
    readonly_fields = ['sequence_no', 'period_start_date', 'period_end_date', 'opening_book_value', 'depreciation_amount', 'closing_book_value', 'is_posted']
    can_delete      = False
    max_num         = 0


@admin.register(AssetDepreciationBook)
class AssetDepreciationBookAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'book_name', 'book_type', 'depreciation_method', 'cost_basis', 'current_book_value', 'is_primary', 'is_closed']
    list_filter   = ['book_type', 'depreciation_method', 'is_primary', 'is_closed', 'is_active']
    search_fields = ['asset__asset_code', 'asset__name', 'book_name']
    raw_id_fields = ['asset', 'asset_account', 'accumulated_depreciation_account', 'depreciation_expense_account', 'currency']
    readonly_fields = ['current_book_value', 'accumulated_depreciation', 'units_consumed', 'created_at', 'updated_at']
    inlines       = [AssetDepreciationScheduleInline]


@admin.register(AssetDepreciationSchedule)
class AssetDepreciationScheduleAdmin(admin.ModelAdmin):
    list_display  = ['book', 'sequence_no', 'period_start_date', 'depreciation_amount', 'closing_book_value', 'is_posted']
    list_filter   = ['is_posted', 'is_revised']
    search_fields = ['book__asset__asset_code', 'book__book_name']
    raw_id_fields = ['book', 'period', 'journal_entry']
    readonly_fields = ['posted_at', 'posted_by_display_name']


@admin.register(AssetAcquisition)
class AssetAcquisitionAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'acquisition_date', 'purchase_price', 'total_cost', 'invoice_number']
    search_fields = ['asset__asset_code', 'asset__name', 'invoice_number']
    raw_id_fields = ['asset', 'journal_entry', 'vendor_subsidiary_entity']
    readonly_fields = ['total_cost', 'created_at']


@admin.register(AssetDisposal)
class AssetDisposalAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'disposal_date', 'disposal_type', 'book_value_at_disposal', 'proceeds', 'gain_loss']
    list_filter   = ['disposal_type']
    search_fields = ['asset__asset_code', 'asset__name']
    raw_id_fields = ['asset', 'journal_entry', 'buyer_subsidiary_entity']
    readonly_fields = ['gain_loss', 'created_at']


@admin.register(AssetRevaluation)
class AssetRevaluationAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'book', 'revaluation_date', 'revaluation_type', 'adjustment_to_gross', 'new_book_value']
    list_filter   = ['revaluation_type']
    search_fields = ['asset__asset_code', 'asset__name']
    raw_id_fields = ['asset', 'book', 'journal_entry']
    readonly_fields = ['adjustment_to_gross', 'adjustment_to_accum_dep', 'new_book_value', 'created_at']


@admin.register(AssetImpairment)
class AssetImpairmentAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'book', 'impairment_date', 'carrying_amount_before', 'recoverable_amount', 'impairment_loss']
    search_fields = ['asset__asset_code', 'asset__name']
    raw_id_fields = ['asset', 'book', 'journal_entry']
    readonly_fields = ['impairment_loss', 'created_at']


@admin.register(AssetTransfer)
class AssetTransferAdmin(admin.ModelAdmin):
    list_display  = ['asset', 'transfer_date', 'from_location', 'to_location', 'from_department', 'to_department']
    search_fields = ['asset__asset_code', 'asset__name']
    raw_id_fields = ['asset', 'journal_entry']
    readonly_fields = ['created_at']


@admin.register(AssetDepreciationRevision)
class AssetDepreciationRevisionAdmin(admin.ModelAdmin):
    list_display  = ['book', 'revision_date', 'revision_type', 'previous_value', 'new_value']
    list_filter   = ['revision_type']
    search_fields = ['book__asset__asset_code', 'book__book_name']
    raw_id_fields = ['book', 'effective_from_period']
    readonly_fields = ['created_at']
