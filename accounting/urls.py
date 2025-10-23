from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.currency_viewset import CurrencyViewSet
from .utils.utility_views import AccountingUtilityViewset

router=DefaultRouter()

app_name='accounting'

router.register(r'currencies',CurrencyViewSet,basename='currency')
router.register('accounting-utils',AccountingUtilityViewset,basename='accounting-utils')

urlpatterns = [
    path('', include(router.urls)),
]
