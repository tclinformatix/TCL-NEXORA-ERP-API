from rest_framework.routers import DefaultRouter

from accounting.reports.bank_treasury.views.report_viewset import BankTreasuryReportViewSet

router = DefaultRouter()
router.register(r'report/bank-treasury', BankTreasuryReportViewSet, basename='report-bank-treasury')
