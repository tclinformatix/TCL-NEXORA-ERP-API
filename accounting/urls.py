from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views.currency_viewset import CurrencyViewSet

router=DefaultRouter()

app_name='accounting'

router.register(r'currencies',CurrencyViewSet,basename='currency')

urlpatterns = [
    path('', include(router.urls)),
]
