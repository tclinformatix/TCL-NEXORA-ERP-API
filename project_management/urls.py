from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .project.views import ProjectViewSet
from .project_type.views import ProjectTypeViewSet
from .project_work.views import ProjectWorksViewSet
from .dashboard.views import DashboardViewSet
from .boq_management.boq_header.views import BOQHeaderViewSet
from .boq_management.boq_header_lineitem.views import BOQHeaderLineItemViewSet

# Create a router
router = DefaultRouter()

# Register viewsets
router.register(r'project-types', ProjectTypeViewSet, basename='project-type')
router.register(r'projects', ProjectViewSet, basename='project')
router.register(r'project-works', ProjectWorksViewSet, basename='project-work')
router.register(r'dashboard', DashboardViewSet, basename='dashboard')
router.register(r'boq-management/boq-header',BOQHeaderViewSet,basename='boq-header')
router.register(r'boq-management/boq-header-line-items',BOQHeaderLineItemViewSet,basename='boq-header-line-items')

app_name = 'project_management'

urlpatterns = [
    path('', include(router.urls)),
]