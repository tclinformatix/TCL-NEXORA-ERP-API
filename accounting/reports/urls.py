"""
Accounting report routes.

Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/accounting/reports/`` from ``accounting/urls.py``.

**Every viewset here must stay mounted.** ``@require_hrm_permission`` registers its feature at
import time, and the registry resolves the root URLConf to trigger that import — an unmounted
viewset silently vanishes from the permission registry and every non-superuser gets a permanent
403. See the note at the foot of ``accounting/urls.py``.

Distinct from the pre-existing single-document exporters registered directly in
``accounting/urls.py`` (``report/movement/…``), which back the interactive drill-down explorer
and are untouched by this hub.
"""

from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .base.lookup_views import AccountingReportLookupViewSet
from .catalogue.views import AccountingReportCatalogueViewSet

from .trial_balance.views import TrialBalanceReportViewSet
from .balance_sheet.views import BalanceSheetReportViewSet
from .income_statement.views import IncomeStatementReportViewSet
from .cash_flow_statement.views import CashFlowStatementReportViewSet
from .equity_changes.views import EquityChangesReportViewSet
from .pl_comparative.views import ComparativeProfitLossReportViewSet
from .financial_ratios.views import FinancialRatiosReportViewSet

from .general_ledger.views import GeneralLedgerReportViewSet
from .voucher_register.views import VoucherRegisterReportViewSet
from .journal_line_register.views import JournalLineRegisterReportViewSet
from .voucher_pipeline.views import VoucherPipelineReportViewSet
from .voucher_reversal.views import VoucherReversalReportViewSet
from .voucher_sequence_audit.views import VoucherSequenceAuditReportViewSet

from .ap_aging.views import APAgingReportViewSet
from .gr_ir.views import GRIRReportViewSet
from .tax_register.views import AITRegisterReportViewSet, VATRegisterReportViewSet

app_name = 'accounting_reports'

router = DefaultRouter()

# Hub metadata (report catalogue + filter option sources)
router.register(r'catalogue', viewset=AccountingReportCatalogueViewSet,
                basename='accounting-report-catalogue')
router.register(r'lookups', viewset=AccountingReportLookupViewSet,
                basename='accounting-report-lookups')

# Group 1 — Financial Statements
router.register(r'trial-balance', viewset=TrialBalanceReportViewSet,
                basename='report-trial-balance')
router.register(r'balance-sheet', viewset=BalanceSheetReportViewSet,
                basename='report-balance-sheet')
router.register(r'income-statement', viewset=IncomeStatementReportViewSet,
                basename='report-income-statement')
router.register(r'cash-flow-statement', viewset=CashFlowStatementReportViewSet,
                basename='report-cash-flow-statement')
router.register(r'equity-changes', viewset=EquityChangesReportViewSet,
                basename='report-equity-changes')
router.register(r'pl-comparative', viewset=ComparativeProfitLossReportViewSet,
                basename='report-pl-comparative')
router.register(r'financial-ratios', viewset=FinancialRatiosReportViewSet,
                basename='report-financial-ratios')

# Group 2 — General Ledger & Vouchers
router.register(r'general-ledger', viewset=GeneralLedgerReportViewSet,
                basename='report-general-ledger')
router.register(r'voucher-register', viewset=VoucherRegisterReportViewSet,
                basename='report-voucher-register')
router.register(r'journal-line-register', viewset=JournalLineRegisterReportViewSet,
                basename='report-journal-line-register')
router.register(r'voucher-pipeline', viewset=VoucherPipelineReportViewSet,
                basename='report-voucher-pipeline')
router.register(r'voucher-reversal', viewset=VoucherReversalReportViewSet,
                basename='report-voucher-reversal')
router.register(r'voucher-sequence-audit', viewset=VoucherSequenceAuditReportViewSet,
                basename='report-voucher-sequence-audit')

# Group 3 — Receivables, Payables & Parties
router.register(r'ap-aging', viewset=APAgingReportViewSet,
                basename='report-ap-aging')
router.register(r'gr-ir', viewset=GRIRReportViewSet,
                basename='report-gr-ir')

# Group 5 — Tax & Statutory
router.register(r'vat-register', viewset=VATRegisterReportViewSet,
                basename='report-vat-register')
router.register(r'ait-register', viewset=AITRegisterReportViewSet,
                basename='report-ait-register')

urlpatterns = [
    path('', include(router.urls)),
]
