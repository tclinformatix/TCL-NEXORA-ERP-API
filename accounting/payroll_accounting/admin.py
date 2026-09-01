"""
Payroll Accounting admin.

Read-mostly. The supported way to configure payroll accounting is the API
(``/accounting/payroll-accounting-config/``), which audit-logs every change; these
registrations exist so an operator can inspect and repair configuration directly.
"""

from django.contrib import admin
from django.utils.html import format_html

from .models import (
    PayrollAccountingConfig,
    PayrollComponentAccountMap,
    PayrollEmployeeCostCenter,
    PayrollLocationCostCenterMap,
)


# The account fields a posting cannot proceed without. Mirrors the required set
# reported by the config-status endpoint.
_CORE_FIELDS = (
    'payroll_journal',
    'basic_salary_expense',
    'salary_payable',
)


@admin.register(PayrollAccountingConfig)
class PayrollAccountingConfigAdmin(admin.ModelAdmin):
    list_display = ('company', 'readiness', 'payroll_journal', 'salary_payable', 'updated_at')
    search_fields = ('company__company_name',)
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ()

    fieldsets = (
        ('Company', {'fields': ('id', 'company')}),
        ('Journals', {'fields': ('payroll_journal', 'disbursement_journal')}),
        ('Expense accounts', {
            'fields': (
                'basic_salary_expense', 'allowance_expense_default',
                'overtime_expense', 'bonus_expense',
            ),
        }),
        ('Liability / control accounts', {
            'fields': ('salary_payable', 'tax_payable', 'other_deductions_payable_default'),
        }),
        ('Employee control accounts', {
            'description': (
                'These carry the per-employee subsidiary tag. Each should have an '
                'AccountSubLedgerPolicy with strictness=REQUIRED and allow_employee=True.'
            ),
            'fields': ('employee_loan_receivable', 'employee_advance', 'loan_interest_income'),
        }),
        ('Opening balances', {
            'description': (
                'Contra account for legacy loans and advances brought onto the ledger by '
                'backfill_employee_opening_balances.'
            ),
            'fields': ('employee_control_opening_balance',),
        }),
        ('Payment sources', {'fields': ('default_payroll_bank_account', 'default_cash_account')}),
        ('Audit', {'fields': ('created_at', 'updated_at')}),
    )

    def readiness(self, obj):
        missing = [f for f in _CORE_FIELDS if getattr(obj, f'{f}_id', None) is None]
        if missing:
            return format_html(
                '<span style="color:#ef4444;font-weight:600;">Incomplete</span> '
                '<span style="color:#777;">({})</span>',
                ', '.join(missing),
            )
        return format_html('<span style="color:#10b981;font-weight:600;">Ready</span>')

    readiness.short_description = 'Core accounts'


@admin.register(PayrollComponentAccountMap)
class PayrollComponentAccountMapAdmin(admin.ModelAdmin):
    list_display = (
        'company', 'component_kind', 'component_label', 'component_ref_id',
        'account', 'is_active',
    )
    list_filter = ('component_kind', 'is_active')
    search_fields = ('component_label', 'component_ref_id', 'company__company_name')
    readonly_fields = ('id', 'created_at', 'updated_at')


@admin.register(PayrollEmployeeCostCenter)
class PayrollEmployeeCostCenterAdmin(admin.ModelAdmin):
    list_display = (
        'employee', 'cost_center', 'assignment_reason', 'is_active', 'updated_at',
    )
    list_filter = ('assignment_reason', 'is_active')
    search_fields = (
        'employee__employee_id', 'employee__employee_full_name', 'company__company_name',
    )
    readonly_fields = ('id', 'created_at', 'updated_at')
    autocomplete_fields = ()


@admin.register(PayrollLocationCostCenterMap)
class PayrollLocationCostCenterMapAdmin(admin.ModelAdmin):
    list_display = (
        'company', 'location_label', 'location_reference_id', 'cost_center', 'is_active',
    )
    list_filter = ('is_active',)
    search_fields = ('location_label', 'location_reference_id', 'company__company_name')
    readonly_fields = ('id', 'created_at', 'updated_at')
