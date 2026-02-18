from django.urls import path
from . import views
from .views import ServiceHealthCheck
from .service_client import WebhookReceiver

urlpatterns = [
    # Health check
    # path('health/', views.health_check, name='health_check'),
    path('health/',view=ServiceHealthCheck.as_view({'get':'health'}),name='service-health-check'),

    
    # User endpoints
    path('user/profile/', views.user_profile, name='user_profile'),
    path('webhook/',WebhookReceiver.as_view(),name='webhook')
]