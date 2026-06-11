from rest_framework.routers import DefaultRouter

from accounting.cash_forecasting.views.forecast_viewset import CashForecastViewSet

router = DefaultRouter()
router.register(r'cash-forecast', CashForecastViewSet, basename='cash-forecast')
