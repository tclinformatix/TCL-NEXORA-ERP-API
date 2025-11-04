from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .configuration.views.currency_viewset import CurrencyViewSet
from .configuration.views.fx_rate_viewset import FxRateViewset
from .utility_funcs.utility_views import AccountingUtilityViewset
from .configuration.views.fiscal_year_viewset import FiscalYearViewSet
from .configuration.views.fiscal_period_viewset import FiscalPeriodViewSet
from .configuration.views.accounting_configuration_viewset import CompanyAccountingConfigViewSet
from .accounts.views.account_viewset import AccountViewSet
from .journal.views.journal_viewset import JournalViewset
from .journal.views.journal_entry_viewset import JournalEntryViewset

from .utility_funcs.utility_views import AccountingUtilityViewset

router=DefaultRouter()

app_name='accounting'

router.register(r'currencies',CurrencyViewSet,basename='currency')
router.register(r'fx-rate',viewset=FxRateViewset,basename='fx-rate')
router.register(r'fiscal-year',FiscalYearViewSet,basename='fiscal-year')
router.register(r'fiscal-period',FiscalPeriodViewSet,basename='fiscal-period')
router.register(r'configuration',viewset=CompanyAccountingConfigViewSet,basename='configuration')
router.register(r'account',viewset=AccountViewSet,basename='account')
router.register(r'journal',viewset=JournalViewset,basename='journal')
router.register(r'journal-entry',viewset=JournalEntryViewset,basename='journal-entry')

router.register('accounting-utils',AccountingUtilityViewset,basename='accounting-utils')

urlpatterns = [
    path('', include(router.urls)),
]
