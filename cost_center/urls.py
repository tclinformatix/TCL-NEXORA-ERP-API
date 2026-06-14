from rest_framework.routers import DefaultRouter

from cost_center.views import CostCenterViewSet, CostCenterTypeViewSet

# =====================================================
# Cost Center / Cost Center Type
# =====================================================
# Mounted under accounting (see accounting/urls.py) so endpoints live at
# /api/accounting/cost-center/... and /api/accounting/cost-center-type/...
#
# CostCenter endpoints:
#   GET    /accounting/cost-center/fetch/                 - List cost centers (filters: company, cost_center_type, is_active, search)
#   GET    /accounting/cost-center/{id}/get/             - Cost center detail
#   POST   /accounting/cost-center/create/               - Create cost center
#   PUT    /accounting/cost-center/{id}/update/          - Update cost center
#   DELETE /accounting/cost-center/{id}/delete/          - Delete (guarded by PROTECT)
#   POST   /accounting/cost-center/{id}/deactivate/      - Soft delete
#
# CostCenterType endpoints:
#   GET    /accounting/cost-center-type/fetch/           - List types
#   POST   /accounting/cost-center-type/create/          - Create type
#   PUT    /accounting/cost-center-type/{id}/update/     - Update type
#   DELETE /accounting/cost-center-type/{id}/delete/     - Delete type
router = DefaultRouter()
router.register(r'cost-center', CostCenterViewSet, basename='cost-center')
router.register(r'cost-center-type', CostCenterTypeViewSet, basename='cost-center-type')
