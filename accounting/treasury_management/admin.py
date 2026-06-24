from django.contrib import admin

from .models import TreasuryAccrual, TreasuryInstrument


class TreasuryAccrualInline(admin.TabularInline):
    model = TreasuryAccrual
    extra = 0
    readonly_fields = ('created_at',)
    fields = ('accrual_date', 'amount', 'journal_entry', 'created_at')


@admin.register(TreasuryInstrument)
class TreasuryInstrumentAdmin(admin.ModelAdmin):
    list_display = (
        'reference_no', 'instrument_type', 'company', 'principal',
        'rate', 'start_date', 'maturity_date', 'status', 'created_at',
    )
    list_filter = ('instrument_type', 'status', 'company')
    search_fields = ('reference_no', 'company__company_name')
    raw_id_fields = (
        'company', 'bank_account', 'currency',
        'gl_asset_account', 'interest_income_account', 'cost_center',
        'created_by',
    )
    readonly_fields = (
        'id', 'reference_no', 'accrued_interest',
        'placement_journal_entry', 'maturity_journal_entry',
        'created_at', 'created_by',
    )
    fieldsets = (
        ('Identification', {
            'fields': ('id', 'reference_no', 'company', 'instrument_type', 'status'),
        }),
        ('Financial Details', {
            'fields': ('principal', 'rate', 'currency', 'accrued_interest'),
        }),
        ('Dates', {
            'fields': ('start_date', 'maturity_date'),
        }),
        ('Accounts', {
            'fields': ('bank_account', 'gl_asset_account', 'interest_income_account', 'cost_center'),
        }),
        ('Journal Entries', {
            'fields': ('placement_journal_entry', 'maturity_journal_entry'),
        }),
        ('Audit', {
            'fields': ('created_at', 'created_by'),
        }),
    )
    inlines = [TreasuryAccrualInline]
    date_hierarchy = 'maturity_date'


@admin.register(TreasuryAccrual)
class TreasuryAccrualAdmin(admin.ModelAdmin):
    list_display = ('instrument', 'accrual_date', 'amount', 'journal_entry', 'created_at')
    list_filter = ('accrual_date',)
    search_fields = ('instrument__reference_no',)
    readonly_fields = ('id', 'created_at')
    raw_id_fields = ('instrument', 'journal_entry')
