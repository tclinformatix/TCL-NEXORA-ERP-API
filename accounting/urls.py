from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.currency_viewset import CurrencyViewSet
from .views.fx_rate_viewset import FxRateViewset
from .utility_funcs.utility_views import AccountingUtilityViewset

router=DefaultRouter()

app_name='accounting'

router.register(r'currencies',CurrencyViewSet,basename='currency')
router.register(r'fx-rate',viewset=FxRateViewset,basename='fx-rate')

router.register('accounting-utils',AccountingUtilityViewset,basename='accounting-utils')

urlpatterns = [
    path('', include(router.urls)),
]
