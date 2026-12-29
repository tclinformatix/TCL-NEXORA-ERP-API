from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .asset_management.urls import router as asset_router
from .bank_management.urls import router as bank_router
from .payment_management.urls import router as payment_router
from .receipt_management.urls import router as receipt_router
from .bank_reconciliation.urls import router as reconciliation_router
from .cheque_management.urls import router as cheque_router
from .voucher_attachments.urls import router as voucher_attachment_router
from .electronic_banking.urls import router as eft_router
from .cash_management.urls import router as cash_mgmt_router
from .treasury_management.urls import router as treasury_router
from .loan_management.urls import router as loan_router
from .trade_finance.urls import router as trade_finance_router
from .cash_forecasting.urls import router as forecast_router
from .fx_management.urls import router as fx_router
from .payroll_accounting.urls import router as payroll_accounting_router
from .reports.bank_treasury.urls import router as bt_report_router
from cost_center.urls import router as cost_center_router
from .configuration.views.currency_viewset import CurrencyViewSet
from .configuration.views.fx_rate_viewset import FxRateViewset
from .utility_funcs.utility_views import AccountingUtilityViewset
from .configuration.views.fiscal_year_viewset import FiscalYearViewSet
from .configuration.views.fiscal_period_viewset import FiscalPeriodViewSet
from .configuration.views.accounting_configuration_viewset import CompanyAccountingConfigViewSet
from .accounts.views.account_viewset import AccountViewSet
from .journal.views.journal_viewset import JournalViewset
from .journal.views.journal_entry_viewset import JournalEntryViewset
from .subsidiary_ledger_management.views.subsidiary_ledger_entity_viewset import SubsidiaryEntityViewSet
from .subsidiary_ledger_management.views.subsidiary_ledger_policy_viewset import AccountSubLedgerPolicyViewSet
from .subsidiary_ledger_management.views.subsidiary_ledger_report_viewset import SubsidiaryLedgerReportViewSet
from .tax_management.views.tax_code_viewset import TaxCodeViewSet
from .accounting_movement.views.accounting_movement_views import AccountingMovementViewSet
from .reports.accounting_movement.views.accounting_movement_report_viewset import AccountingMovementReportViewSet
from .reports.accounting_movement.views.accounting_movement_journal_lines_viewset import AccountingMovementJournalLinesReportViewSet
from .reports.accounting_movement.views.accounting_movement_report_journal_entry_viewset import AccountingMovementJournalEntryReportViewSet

from .utility_funcs.utility_views import AccountingUtilityViewset

router=DefaultRouter()

app_name='accounting'


# =====================================================
# Currency
# =====================================================
# API: CurrencyViewSet
# Endpoints:
#   GET    /accounting/currencies/                          - List of all currencies
#   POST    /accounting/currencies/create-currency/        - Create currency
#   PUT     /accounting/currencies/update-currency/<id>/          - Update currency
#   DELETE  /accounting/currencies/delete-currency/<id>/         - Delete currency
#   GET     /accounting/currencies/get-currency-history/<id>/         - Curreny History with ID
#   GET     /accounting/currencies/get-currency-model-history/        - Currency Model History
router.register(r'currencies',CurrencyViewSet,basename='currency')




# =====================================================
# Fax Rate
# =====================================================
# API: FxRateViewse
# Endpoints:
#   GET    /accounting/fx-rate/get-fxrates/                          - List of all fax rates
#   GET    /accounting/fx-rate/<id>/get-fxrate/        - Get fx rate with ID
#   POST     /accounting/fx-rate/create-fxrate/         - Create FX rate
#   PUT     /accounting/fx-rate/update-fxrate/<id>/         - Update FX rate
#   DELETE     /accounting/fx-rate/<id>/delete-fxrate/        - Delete FX rate
#   GET     /accounting//<id>/fx-rate/get-fx-rate-history/        - Get Fx Rate History with ID
#   GET     /accounting/fx-rate/get-fx-rate-model-history/       - Get Fx Rate Model History
router.register(r'fx-rate',viewset=FxRateViewset,basename='fx-rate')



# =====================================================
# Fiscal Year
# =====================================================
# API: FiscalYearViewSet
# Endpoints:
#   GET    /accounting/fiscal-year/                          - List of all fiscal-year
#   POST    /accounting/fiscal-year/create-fiscal-year/        - Create fiscal-year
#   PUT     /accounting/fiscal-year/update-fiscal-year/<id>/          - Update fiscal-year
#   DELETE  /accounting/fiscal-year/delete-fiscal-year/<id>/         - Delete fiscal-year
#   GET     /accounting/fiscal-year/get-fiscal-year-history/<id>/         - Get Fiscal Year History with ID
#   GET     /accounting/fiscal-year/get-fiscal-year-model-history/       - Get Fiscal Year Model History
router.register(r'fiscal-year',FiscalYearViewSet,basename='fiscal-year')



# =====================================================
# Fiscal Period
# =====================================================
# API: FiscalPeriodViewSet
# Endpoints:
#   GET    /accounting/fiscal-period/                          - List of all fiscal-periods
#   POST    /accounting/fiscal-period/create-fiscal-year/        - Create fiscal-period
#   PUT     /accounting/fiscal-period/update-fiscal-period/<id>/          - Update fiscal-period
#   DELETE  /accounting/fiscal-period/delete-fiscal-period/<id>/         - Delete fiscal-period
#   GET     /accounting/fiscal-period/get-fiscal-period-history/<id>/         - Get Fiscal Period History with ID
#   GET     /accounting/fiscal-period/get-fiscal-period-model-history/       - Get Fiscal Period Model History
router.register(r'fiscal-period',FiscalPeriodViewSet,basename='fiscal-period')


# =====================================================
# Company Accounting Configuration
# =====================================================
# API: CompanyAccountingConfigViewSet
# Endpoints:
#   GET    /accounting/configuration/get-configs/           - List of all company accounting configuration
#   GET    /accounting/configuration/<id>/get-config/         - Get a configuration with ID
#   POST    /accounting/configuration/create-config/          - Create company accounting configuration
#   PUT     /accounting/configuration/update-config/<id>/        - Update company accounting configuration
#   DELETE  /accounting/configuration/<id>/delete-config/          - Delete company accounting configuration
#   GET     /accounting/configuration/<id>/get-company-accounting-configuration-history/        - Company Accounting Configuration History with PK
#   GET     /accounting/configuration/get-company-accounting-configuration-model-history/        - Company Accounting Configuration Model History
router.register(r'configuration',viewset=CompanyAccountingConfigViewSet,basename='configuration')




# =====================================================
# Account
# =====================================================
# API: AccountViewSet
# Endpoints:
#   GET     /accounting/account/<id>/get-account-history/        - Account History with PK
#   GET     /accounting/account/get-account-model-history/               - Account Model History
#   GET     /accounting/account/export/pdf/               - Chart of accounts as a PDF tree (export)
#   GET     /accounting/account/export/excel/             - Chart of accounts as Excel (export)
#   GET     /accounting/account/export/json/              - Chart of accounts as JSON (export + export-json)
router.register(r'account',viewset=AccountViewSet,basename='account')

# =====================================================
# Accounting Movement
# =====================================================
# API: AccountingMovementViewSet
# Endpoints:
#   GET    /accounting/movement/fetch-accounts/           - List of Accounts
#   GET    /accounting/movement/fetch-accounting-movement/          - Get accounting movement for an account
router.register(r'movement',viewset=AccountingMovementViewSet,basename='movement')

# =====================================================
# Accounting Movement Report Export
# =====================================================
# API: AccountingMovementReportViewset
# Endpoints:
#   GET    /accounting/report/movement/export-accounting-movement/           - Export Accounting Movement 
router.register(r'report/movement',viewset=AccountingMovementReportViewSet,basename='report-movement')


router.register(r'report/movement/journal-lines',viewset=AccountingMovementJournalLinesReportViewSet,basename='report-movement-journal-lines')


router.register(r'report/movement/journal-entry',viewset=AccountingMovementJournalEntryReportViewSet,basename='report-movement-journal-entry')



router.register(r'journal',viewset=JournalViewset,basename='journal')
router.register(r'journal-entry',viewset=JournalEntryViewset,basename='journal-entry')

router.register(r'accounting-utils',AccountingUtilityViewset,basename='accounting-utils')

# =====================================================
# Subsidiary Ledger Management Routes
# =====================================================

# CRUD API: AccountSubledgerPolicy
# Endpoints:
#   GET    /subledger-policy/fetch-policies/           - List policies
#   GET    /subledger-policy/{id}/get-policy/          - Get policy detail
#   GET    /subledger-policy/get-policy-for-account/{account_id}/ - Get policy for account
#   POST   /subledger-policy/create-policy/            - Create policy
#   PUT    /subledger-policy/{id}/update-policy/       - Update policy
#   POST   /subledger-policy/{id}/deactivate-policy/   - Deactivate policy
router.register(r'subledger-policy', AccountSubLedgerPolicyViewSet, basename='subledger-policy')

# Read/search API: SubsidiaryEntity
# Endpoints:
#   GET    /subsidiary-entity/fetch-entities/          - List entities (with filters)
#   GET    /subsidiary-entity/{id}/get-entity/         - Get entity detail
#   POST   /subsidiary-entity/create-entity/           - Create entity
#   PUT    /subsidiary-entity/{id}/update-entity/      - Update entity
#   POST   /subsidiary-entity/{id}/deactivate-entity/  - Deactivate entity
#   GET    /subsidiary-entity/entity-types/            - Get available entity types
router.register(r'subsidiary-entity', SubsidiaryEntityViewSet, basename='subsidiary-entity')

# Ledger Statement and Account Breakdown APIs
# Using a dedicated viewset for ledger reports
# Endpoints:
#   GET    /ledger/subsidiary/{id}/statement/          - Ledger statement for entity
#   GET    /ledger/account/{id}/breakdown/             - Account breakdown by entity
router.register(r'ledger/subsidiary', SubsidiaryLedgerReportViewSet, basename='ledger-subsidiary')
router.register(r'ledger/account', SubsidiaryLedgerReportViewSet, basename='ledger-account')

# =====================================================
# Tax Codes (VAT input / AIT withholding master)
# =====================================================
router.register(r'tax-codes', TaxCodeViewSet, basename='tax-code')

urlpatterns = [
    path('', include(router.urls)),
    path('', include(asset_router.urls)),
    path('', include(bank_router.urls)),
    path('', include(payment_router.urls)),
    path('', include(receipt_router.urls)),
    path('', include(reconciliation_router.urls)),
    path('', include(cheque_router.urls)),
    path('', include(voucher_attachment_router.urls)),
    path('', include(eft_router.urls)),
    path('', include(cash_mgmt_router.urls)),
    path('', include(treasury_router.urls)),
    path('', include(loan_router.urls)),
    path('', include(trade_finance_router.urls)),
    path('', include(forecast_router.urls)),
    path('', include(fx_router.urls)),
    # Mandatory: registry.load_all_permission_modules() resolves the root URLConf to
    # trigger @require_hrm_permission at import time. An unmounted viewset silently
    # vanishes from the permission registry and every non-superuser gets a permanent 403.
    path('', include(payroll_accounting_router.urls)),
    path('', include(bt_report_router.urls)),
    path('', include(cost_center_router.urls)),

    # The reports hub. Its own router (accounting/reports/urls.py) is mounted under a
    # prefix rather than flat, so every report lives at
    # /api/accounting/reports/<slug>/{preview,pdf,excel}/ and the frontend needs one
    # base path. The mandatory-mount note above applies to it too.
    path('reports/', include('accounting.reports.urls')),
]
