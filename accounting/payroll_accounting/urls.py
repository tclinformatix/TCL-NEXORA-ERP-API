from rest_framework.routers import DefaultRouter

from accounting.payroll_accounting.views.payroll_config_viewset import (
    PayrollAccountingConfigViewSet,
)
from accounting.payroll_accounting.views.component_map_viewset import (
    PayrollComponentAccountMapViewSet,
    PayrollEmployeeCostCenterViewSet,
    PayrollLocationCostCenterMapViewSet,
)

router = DefaultRouter()

# =====================================================
# Payroll Accounting Config (one per company)
# =====================================================
# Endpoints:
#   GET    /accounting/payroll-accounting-config/utils/                          - Dropdown data
#   GET    /accounting/payroll-accounting-config/get-config/?company_id=         - Get config
#   GET    /accounting/payroll-accounting-config/config-status/?company_id=      - Postable? what's missing?
#   POST   /accounting/payroll-accounting-config/set-config/                     - Create/update all
#   POST   /accounting/payroll-accounting-config/set-expense-config/             - Create/update expense group
#   POST   /accounting/payroll-accounting-config/set-liability-config/           - Create/update liability group
#   POST   /accounting/payroll-accounting-config/set-payment-config/             - Create/update payment group
#   GET    /accounting/payroll-accounting-config/{id}/get-payroll-accounting-config-history/
#   GET    /accounting/payroll-accounting-config/get-payroll-accounting-config-model-history/
router.register(
    r'payroll-accounting-config', PayrollAccountingConfigViewSet,
    basename='payroll-accounting-config',
)

# =====================================================
# Payroll Component -> Account mapping
# =====================================================
# Endpoints:
#   GET    /accounting/payroll-component-map/fetch-mappings/?company_id=         - List
#   GET    /accounting/payroll-component-map/{id}/get-mapping/                   - Detail
#   POST   /accounting/payroll-component-map/create-mapping/                     - Create
#   POST   /accounting/payroll-component-map/bulk-set-mappings/                  - Bulk upsert
#   PUT    /accounting/payroll-component-map/{id}/update-mapping/                - Update
#   POST   /accounting/payroll-component-map/{id}/deactivate-mapping/            - Soft delete
#   GET    /accounting/payroll-component-map/{id}/get-mapping-history/
#   GET    /accounting/payroll-component-map/get-mapping-model-history/
router.register(
    r'payroll-component-map', PayrollComponentAccountMapViewSet,
    basename='payroll-component-map',
)

# =====================================================
# Payroll Employee -> Cost Center assignment
# =====================================================
# The prompt shown when a payroll run is created, and the screen that manages it after.
# Endpoints:
#   GET    /accounting/payroll-employee-cost-center/unassigned-employees/?company_id=
#          -> {employees: [...], count, cost_centers: [...]} — who needs one, and the options
#   GET    /accounting/payroll-employee-cost-center/fetch-assignments/?company_id=
#   POST   /accounting/payroll-employee-cost-center/assign/                  - One employee
#   POST   /accounting/payroll-employee-cost-center/bulk-assign/             - Many, atomically
#   PUT    /accounting/payroll-employee-cost-center/{id}/update-assignment/  - Edit
#   POST   /accounting/payroll-employee-cost-center/{id}/deactivate-assignment/
#   GET    /accounting/payroll-employee-cost-center/{id}/get-assignment-history/
router.register(
    r'payroll-employee-cost-center', PayrollEmployeeCostCenterViewSet,
    basename='payroll-employee-cost-center',
)

# =====================================================
# Payroll Location -> Cost Center mapping
# =====================================================
# Endpoints:
#   GET    /accounting/payroll-location-cost-center-map/fetch-mappings/?company_id=
#   GET    /accounting/payroll-location-cost-center-map/multi-cost-center-locations/?company_id=
#   POST   /accounting/payroll-location-cost-center-map/create-mapping/
#   PUT    /accounting/payroll-location-cost-center-map/{id}/update-mapping/
#   POST   /accounting/payroll-location-cost-center-map/{id}/deactivate-mapping/
#   GET    /accounting/payroll-location-cost-center-map/{id}/get-mapping-history/
router.register(
    r'payroll-location-cost-center-map', PayrollLocationCostCenterMapViewSet,
    basename='payroll-location-cost-center-map',
)
