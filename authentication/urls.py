from django.urls import path
from . import views

urlpatterns = [
    # Health check
    path('health/', views.health_check, name='health_check'),
    
    # User endpoints
    path('user/profile/', views.user_profile, name='user_profile'),
]