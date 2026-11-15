"""
Production report routes. Each report exposes the same three endpoints under its slug::

    GET  reports/<slug>/preview/   JSON sections for the on-screen hub
    GET  reports/<slug>/pdf/       inline PDF (opens in a new browser tab)
    GET  reports/<slug>/excel/     .xlsx download (live formulas + charts)

Mounted at ``/api/production/reports/`` (``production/urls.py``).
"""
from rest_framework.routers import DefaultRouter

from .absorption.views import AbsorptionReportViewSet
from .base.lookup_views import ProductionReportLookupViewSet
from .catalogue.views import ProductionReportCatalogueViewSet
from .cost_per_unit.views import CostPerUnitReportViewSet
from .material_consumption.views import MaterialConsumptionReportViewSet
from .order_register.views import ProductionOrderRegisterReportViewSet
from .plant_pnl.views import PlantPnLReportViewSet
from .production_output.views import ProductionOutputReportViewSet
from .production_yield.views import YieldReportViewSet
from .wip_balance.views import WIPBalanceReportViewSet
from .work_center_utilisation.views import WorkCenterUtilisationReportViewSet

router = DefaultRouter()
router.register(r'catalogue', ProductionReportCatalogueViewSet, basename='production-report-catalogue')
router.register(r'lookups', ProductionReportLookupViewSet, basename='production-report-lookups')

REPORT_VIEWSETS = {
    'production-order-register': ProductionOrderRegisterReportViewSet,
    'production-output': ProductionOutputReportViewSet,
    'production-yield': YieldReportViewSet,
    'material-consumption': MaterialConsumptionReportViewSet,
    'cost-per-unit': CostPerUnitReportViewSet,
    'wip-balance': WIPBalanceReportViewSet,
    'absorption-vs-actual': AbsorptionReportViewSet,
    'plant-pnl': PlantPnLReportViewSet,
    'work-center-utilisation': WorkCenterUtilisationReportViewSet,
}
for slug, viewset in REPORT_VIEWSETS.items():
    router.register(slug, viewset, basename=f'production-report-{slug}')

urlpatterns = router.urls
