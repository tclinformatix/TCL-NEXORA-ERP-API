from rest_framework.routers import DefaultRouter

from accounting.payroll_accounting.views.payroll_config_viewset import (
    PayrollAccountingConfigViewSet,
)
from accounting.payroll_accounting.views.component_map_viewset import (
    PayrollComponentAccountMapViewSet,
    PayrollEmployeeCostCenterViewSet,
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

# Cost centres themselves — including which one payroll defaults to for a location — are
# tagged in exactly one place: `cost_center.urls` (Accounting Configuration > Cost Center).
# There used to be a second, parallel mapping here (payroll-location-cost-center-map); it
# duplicated that screen and the two could disagree about which centre a location charged
# to. See CostCenter.is_payroll_default and accounting/payroll_accounting/utils/
# config_resolver.py:build_cost_center_map.
