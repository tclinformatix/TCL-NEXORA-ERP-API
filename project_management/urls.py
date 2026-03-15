from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .project.views import ProjectViewSet
from .project_type.views import ProjectTypeViewSet
from .project_work.views import ProjectWorksViewSet
from .dashboard.views import DashboardViewSet
from .boq_management.boq_header.views import BOQHeaderViewSet
from .boq_management.boq_header_lineitem.views import BOQHeaderLineItemViewSet
from .budgeting_and_estimation.boq_budgeting_header.views import BOQBudgetingHeaderViewSet
from .budgeting_and_estimation.boq_budgeting_version.views import BOQBudgetVersionViewSet
from .budgeting_and_estimation.boq_budgeting_line.views import BOQBudgetingLineViewSet
from .utility_funcs.utility_views import ProjectManagementUtilityViewset

# Create a router
router = DefaultRouter()

# Register viewsets
router.register(r'project-types', ProjectTypeViewSet, basename='project-type')
router.register(r'projects', ProjectViewSet, basename='project')
router.register(r'project-works', ProjectWorksViewSet, basename='project-work')
router.register(r'dashboard', DashboardViewSet, basename='dashboard')
router.register(r'boq-management/boq-header',BOQHeaderViewSet,basename='boq-header')
router.register(r'boq-management/boq-header-line-items',BOQHeaderLineItemViewSet,basename='boq-header-line-items')
router.register(r'budgeting-and-estimation/boq-budgeting-header',BOQBudgetingHeaderViewSet,basename='boq-budgeting-header')
router.register(r'budgeting-and-estimation/boq-budgeting-version',BOQBudgetVersionViewSet,basename='boq-budget-version')
router.register(r'budgeting-and-estimation/boq-budgeting-line',BOQBudgetingLineViewSet,basename='boq-budgeting-line')

router.register(r'project-management-utils',ProjectManagementUtilityViewset,basename='project-management-utils')

app_name = 'project_management'

urlpatterns = [
    path('', include(router.urls)),
]