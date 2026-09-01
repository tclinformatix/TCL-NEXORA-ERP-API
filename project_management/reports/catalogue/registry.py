"""
The project report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the category
nav, the report cards and each report's filter panel from what it finds here, so
adding a report is a backend-only change plus its report folder. Mirrors
``requisition_management.reports.catalogue.registry``.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and always required.

``default_days`` is the period a dated report covers when the user has not
picked dates. It is the single source of truth for that window: :func:`catalogue`
turns it into concrete ``date_from`` / ``date_to`` defaults so the hub's date
pickers show the period up front, and each report's utils reads the same number
through :func:`window_days` for its own fallback. Project windows default wider
than requisition's 30 days — a construction project runs for years, and a
month's slice of one says very little.

``financial: True`` marks a report gated on ``project-financial-reports`` rather
than ``project-reports``; the hub uses it to grey out the cards a user cannot
open. It must match the ViewSet base the report is actually built on — the
catalogue test asserts that.
"""

from datetime import date, timedelta

GROUPS = [
    {'key': 'financial', 'label': 'Project Financials',
     'description': 'What the project earned, what it cost, and what is left — P&L, '
                    'the cost ledger behind it, funding, billing and WIP.',
     'icon': 'solar:dollar-minimalistic-broken'},
    {'key': 'budget', 'label': 'Budget & Cost Control',
     'description': 'Budget against commitment and actual — consumption, variance, '
                    'open obligations and the forecast to completion.',
     'icon': 'solar:wallet-money-broken'},
    {'key': 'resources', 'label': 'Materials, Procurement & Assets',
     'description': 'What was requisitioned, bought, issued, consumed and run on site.',
     'icon': 'solar:box-minimalistic-broken'},
    {'key': 'execution', 'label': 'Structure, Scope & Progress',
     'description': 'The work breakdown with cost rolled up at every level, physical '
                    'and financial progress, and the executive one-pager.',
     'icon': 'solar:sitemap-broken'},
    {'key': 'portfolio', 'label': 'Portfolio',
     'description': 'Every project side by side — ranked by margin, cost and health.',
     'icon': 'solar:widget-5-broken'},
]

# Reusable filter descriptors. ``source`` names a key in the catalogue utils
# payload; ``remote: True`` + ``lookupPath`` names a paginated picker under
# ``reports/lookups/`` for a list too long to ship up front.
FILTER_DEFINITIONS = {
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At', 'type': 'date'},
    'date_basis': {'key': 'date_basis', 'label': 'Date Basis', 'type': 'select',
                   'source': 'date_bases', 'placeholder': 'Transaction Date'},

    # ── the project and its three hierarchies ────────────────────────────────
    'project': {'key': 'project', 'label': 'Project', 'type': 'select',
                'remote': True, 'lookupPath': 'projects', 'placeholder': 'All Projects'},
    'project_required': {'key': 'project', 'label': 'Project', 'type': 'select',
                         'remote': True, 'lookupPath': 'projects',
                         'placeholder': 'Select a project…', 'required': True},
    'project_work': {'key': 'project_work', 'label': 'Project Work / Division',
                     'type': 'select', 'remote': True, 'lookupPath': 'project-works',
                     'placeholder': 'All Divisions',
                     'dependsOn': 'project', 'dependsOnParam': 'project'},
    'work_type': {'key': 'work_type', 'label': 'Work Type', 'type': 'select',
                  'remote': True, 'lookupPath': 'work-types', 'placeholder': 'All Work Types',
                  'dependsOn': 'project', 'dependsOnParam': 'project'},
    'work_breakdown': {'key': 'work_breakdown', 'label': 'Work Breakdown', 'type': 'select',
                       'remote': True, 'lookupPath': 'work-breakdowns',
                       'placeholder': 'All Work Breakdowns',
                       'dependsOn': 'work_type', 'dependsOnParam': 'work_type'},
    'include_descendants': {'key': 'include_descendants', 'type': 'boolean', 'default': True,
                            'label': 'Include sub-levels of the selected node'},

    # ── finance dimensions ───────────────────────────────────────────────────
    'cost_center': {'key': 'cost_center', 'label': 'Cost Center', 'type': 'select',
                    'remote': True, 'lookupPath': 'cost-centers',
                    'placeholder': 'All Cost Centers',
                    'dependsOn': 'project', 'dependsOnParam': 'project'},
    'account': {'key': 'account', 'label': 'Account', 'type': 'select',
                'remote': True, 'lookupPath': 'accounts', 'placeholder': 'All Accounts'},
    'account_type': {'key': 'account_type', 'label': 'Account Type', 'type': 'select',
                     'source': 'account_types', 'placeholder': 'All Types'},
    'contract': {'key': 'contract', 'label': 'Contract', 'type': 'select',
                 'remote': True, 'lookupPath': 'contracts', 'placeholder': 'All Contracts',
                 'dependsOn': 'project', 'dependsOnParam': 'project'},
    'cost_type': {'key': 'cost_type', 'label': 'Cost Type', 'type': 'select',
                  'source': 'cost_types', 'placeholder': 'All Cost Types'},
    # Every leg of every voucher carries a cost center, so an unrestricted
    # project ledger nets bank, payable and income lines into its total and
    # stops being a cost report. Expense-only is the default and the basis that
    # ties to the P&L; the full ledger stays one click away.
    'ledger_basis': {'key': 'ledger_basis', 'label': 'Ledger Basis', 'type': 'select',
                     'source': 'ledger_bases', 'placeholder': 'Cost accounts only',
                     'default': 'cost'},

    # ── items, vendors, people ───────────────────────────────────────────────
    'item_category': {'key': 'item_category', 'label': 'Item Category', 'type': 'select',
                      'remote': True, 'lookupPath': 'item-categories',
                      'placeholder': 'All Categories'},
    'item': {'key': 'item', 'label': 'Item', 'type': 'select',
             'remote': True, 'lookupPath': 'items', 'placeholder': 'All Items',
             'dependsOn': 'item_category', 'dependsOnParam': 'item_category'},
    'vendor': {'key': 'vendor', 'label': 'Vendor', 'type': 'select',
               'remote': True, 'lookupPath': 'vendors', 'placeholder': 'All Vendors'},
    'manager': {'key': 'manager', 'label': 'Project Manager', 'type': 'select',
                'remote': True, 'lookupPath': 'employees', 'placeholder': 'All Managers'},

    # ── shaping and toggles ──────────────────────────────────────────────────
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Default grouping'},
    'period': {'key': 'period', 'label': 'Period', 'type': 'select',
               'source': 'periods', 'placeholder': 'Month'},
    'status': {'key': 'status', 'label': 'Status', 'type': 'select',
               'source': 'statuses', 'placeholder': 'All Statuses'},
    'include_unposted': {'key': 'include_unposted', 'type': 'boolean', 'default': False,
                         'label': 'Include unposted (draft) vouchers'},
    'include_unassigned': {'key': 'include_unassigned', 'type': 'boolean', 'default': True,
                           'label': 'Show spend not tagged to any project'},
    'include_draft': {'key': 'include_draft', 'type': 'boolean', 'default': False,
                      'label': 'Include drafts'},
    'include_zero': {'key': 'include_zero', 'type': 'boolean', 'default': False,
                     'label': 'Include zero-value rows'},
    'over_budget_only': {'key': 'over_budget_only', 'type': 'boolean', 'default': False,
                         'label': 'Only lines over budget'},
    'search': {'key': 'search', 'label': 'Search', 'type': 'text',
               'placeholder': 'Name, code or reference…'},
}

PERIOD = ['date_from', 'date_to']
#: The hierarchy filters almost every project report offers.
STRUCTURE = ['project_work', 'work_type', 'work_breakdown', 'include_descendants']


REPORTS = [
    # ── Group A — Project Financials ────────────────────────────────────────
    {
        'slug': 'project-pnl',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Project Profit & Loss',
        'subtitle': 'Revenue against cost, and the margin between',
        'description': ('Revenue recognised and certified against cost incurred, by cost '
                        'type and account, giving gross margin and margin % for the '
                        'project. The statement management asks for first.'),
        'icon': 'solar:chart-2-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + ['contract', 'cost_center',
                                                    'include_unposted'],
    },
    {
        'slug': 'project-cost-ledger',
        'group': 'financial', 'financial': True, 'default_days': 90,
        'title': 'Project Cost Ledger',
        'subtitle': 'What was spent, on what, and against which voucher',
        'description': ('Every posted charge reaching the project through its cost '
                        'centers — date, voucher, account, party and amount spent — '
                        'banded by account, cost center, month or party. Expense '
                        'accounts only by default, so the total is real cost and agrees '
                        'with the Project P&L. The answer to "where did the money '
                        'actually go".'),
        'icon': 'solar:documents-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['group_by', 'ledger_basis', 'cost_center',
                                           'account', 'account_type',
                                           'include_unposted', 'include_unassigned',
                                           'search'],
    },
    {
        'slug': 'project-cost-summary',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Project Cost Summary',
        'subtitle': 'Cost by account, cost type and cost center',
        'description': ('The cost ledger aggregated — by account group, cost nature '
                        '(capex/opex) and cost center, each with its share of the total '
                        'and the accounts that dominate it.'),
        'icon': 'solar:pie-chart-2-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['cost_center', 'account_type',
                                           'include_unposted', 'include_unassigned'],
    },
    {
        'slug': 'project-investment',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Investment & Funding Position',
        'subtitle': 'Money into the project against money out of it',
        'description': ('What has been put in — WIP capitalised, advances paid, cheques '
                        'issued, purchase commitments — against what has come back: '
                        'certified receipts and client advances, with the net position.'),
        'icon': 'solar:banknote-2-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + ['contract'],
    },
    {
        'slug': 'project-billing-revenue',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Contract Billing & Revenue Recognition',
        'subtitle': 'Contract value, IPC ladder and percentage-of-completion revenue',
        'description': ('Contract value plus approved variation orders to a revised value; '
                        'every interim payment certificate with its gross, escalation, '
                        'retention and advance-recovery lines; and the POC revenue run — '
                        'recognised against billed, unbilled and deferred.'),
        'icon': 'solar:bill-list-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + ['contract', 'status'],
    },
    {
        'slug': 'project-wip',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Work in Progress (WIP)',
        'subtitle': 'Capitalised, relieved and closing balance',
        'description': ('WIP movement and balance per Project ▸ Cost Center ▸ Item '
                        'Category — what was capitalised into the project, what has been '
                        'relieved to cost of sales, and the balance still carried.'),
        'icon': 'solar:layers-minimalistic-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['cost_center', 'item_category'],
    },
    {
        'slug': 'project-retention-advance',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Retention & Advance Register',
        'subtitle': 'Held, released and outstanding — both sides',
        'description': ('Retention held and released against the balance still withheld, '
                        'and advances outstanding with their recovery schedule — for the '
                        'client (IPC) and the subcontractor (RA bill) sides alike.'),
        'icon': 'solar:safe-square-broken', 'orientation': 'landscape',
        'filters': ['project'] + ['contract', 'as_of_date'],
    },
    {
        'slug': 'project-cashflow',
        'group': 'financial', 'financial': True, 'default_days': 365,
        'title': 'Project Cash Flow — Plan vs Actual',
        'subtitle': 'Planned buckets against real cash movement',
        'description': ('Planned inflow and outflow per period against the actual cash '
                        'movement in the general ledger, with the running cumulative and '
                        'the variance that opens between them.'),
        'icon': 'solar:graph-new-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + ['period'],
    },
    {
        'slug': 'project-profitability-ranking',
        'group': 'portfolio', 'financial': True, 'default_days': 365,
        'title': 'Portfolio Profitability Ranking',
        'subtitle': 'Every project ranked by margin',
        'description': ('Every project side by side — contract value, revised value, '
                        'certified, cost, margin and margin %, percent complete and the '
                        'forecast margin at completion — ranked worst-first so the '
                        'projects that need attention surface at the top.'),
        'icon': 'solar:ranking-broken', 'orientation': 'landscape',
        'filters': PERIOD + ['manager', 'include_zero', 'search'],
    },

    # ── Group B — Budget & Cost Control ─────────────────────────────────────
    {
        'slug': 'project-budget-consumption',
        'group': 'budget', 'financial': True, 'default_days': 365,
        'title': 'Budget Consumption (BOQ Utilisation)',
        'subtitle': 'Project ▸ Work ▸ Work Breakdown ▸ Item',
        'description': ('The BOQ budget against what has actually been drawn on it: '
                        'planned quantity, rate and cost versus requisitioned, ordered, '
                        'received and consumed, with what remains available and the '
                        'percentage utilised — banded down the full work hierarchy.'),
        'icon': 'solar:clipboard-check-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + STRUCTURE + ['item_category', 'item',
                                                       'over_budget_only', 'search'],
    },
    {
        'slug': 'project-budget-vs-actual',
        'group': 'budget', 'financial': True, 'default_days': 365,
        'title': 'Budget vs Committed vs Actual',
        'subtitle': 'Variance by cost type and cost center',
        'description': ('Planned against committed and actual, with the variance and '
                        'variance % that follows — by cost type and cost center. Reads '
                        'the materialised budget variance where the engine has computed '
                        'it, and the live ledger where it has not.'),
        'icon': 'solar:scale-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + ['as_of_date', 'cost_center', 'cost_type',
                                           'include_unposted'],
    },
    {
        'slug': 'project-budget-versions',
        'group': 'budget', 'financial': True,
        'title': 'Budget Version Comparison',
        'subtitle': 'Original against every revision',
        'description': ('Each budget version side by side — original, approved revisions '
                        'and the current one — with the line-by-line movement between '
                        'them, the variation orders that drove it and the contingency '
                        'drawn down.'),
        'icon': 'solar:copy-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + ['contract'],
    },
    {
        'slug': 'project-commitments',
        'group': 'budget', 'financial': True, 'default_days': 365,
        'title': 'Open Commitments',
        'subtitle': 'Ordered not received, received not billed',
        'description': ('The obligation already entered into but not yet a cost — '
                        'purchase orders ordered but undelivered, goods received but '
                        'unbilled (GR/IR), and subcontract work orders still open — '
                        'aged, and by vendor.'),
        'icon': 'solar:hand-money-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['vendor', 'search'],
    },
    {
        'slug': 'project-forecast-eac',
        'group': 'budget', 'financial': True,
        'title': 'Forecast at Completion (EVM)',
        'subtitle': 'BAC, EV, AC, CPI, SPI, EAC and VAC',
        'description': ('Earned-value performance for the project — planned value, earned '
                        'value and actual cost giving CPI and SPI, and the estimate to '
                        'and at completion with the variance against budget. Read from '
                        'the forecast engine, never recomputed here.'),
        'icon': 'solar:target-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + ['as_of_date'],
    },

    # ── Group C — Materials, Procurement & Assets ───────────────────────────
    {
        'slug': 'project-material-consumption',
        'group': 'resources', 'default_days': 90,
        'title': 'Material Consumption Register',
        'subtitle': 'Every material issued to the project',
        'description': ('Every issued line — item, quantity, unit cost and value, store, '
                        'date and the work it was issued against — grouped '
                        'Project ▸ Work ▸ Category ▸ Item, with the items that dominate '
                        'consumption ranked.'),
        'icon': 'solar:inbox-out-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + STRUCTURE + ['item_category', 'item', 'search'],
    },
    {
        'slug': 'project-material-reconciliation',
        'group': 'resources', 'default_days': 365,
        'title': 'Material Reconciliation & Wastage',
        'subtitle': 'Theoretical against issued and consumed',
        'description': ('What the BOQ says should have been used against what was issued '
                        'and actually consumed for the output measured — with the wastage '
                        'quantity, percentage and value that falls out of the difference.'),
        'icon': 'solar:trash-bin-trash-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + ['item_category', 'item'],
    },
    {
        'slug': 'project-procurement-spend',
        'group': 'resources', 'default_days': 365,
        'title': 'Project Procurement Spend',
        'subtitle': 'Ordered, received, billed — by vendor',
        'description': ('The purchase chain for the project: orders placed, goods '
                        'received and vendor bills raised, broken down by vendor and item '
                        'category, with what is still owed at each stage.'),
        'icon': 'solar:cart-large-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['vendor', 'item_category', 'search'],
    },
    {
        'slug': 'project-requisition-fulfilment',
        'group': 'resources', 'default_days': 90,
        'title': 'Requisition to Fulfilment',
        'subtitle': 'Requisitioned ▸ ordered ▸ received ▸ issued',
        'description': ('Each requisitioned line followed through to order, receipt and '
                        'issue — quantity and value at every stage, with the shortfall '
                        'still outstanding, per Project ▸ Division.'),
        'icon': 'solar:round-transfer-horizontal-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['project_work', 'include_draft', 'search'],
    },
    {
        'slug': 'project-equipment-asset',
        'group': 'resources', 'default_days': 90,
        'title': 'Equipment & Asset Utilisation',
        'subtitle': 'Run hours, downtime and cost per asset',
        'description': ('Assets deployed to the project — hours run against idle and '
                        'breakdown, fuel and hire cost, and the maintenance work orders '
                        'raised against them with labour, parts and external cost.'),
        'icon': 'solar:wheel-broken', 'orientation': 'landscape',
        'filters': ['project'] + PERIOD + ['cost_center', 'search'],
    },

    # ── Group D — Structure, Scope & Progress ───────────────────────────────
    {
        'slug': 'project-wbs-cost',
        'group': 'execution', 'financial': True,
        'title': 'WBS Cost Rollup',
        'subtitle': 'Budget and actual rolled up at every level',
        'description': ('The work breakdown with money attached — budget, committed, '
                        'actual, variance and percent consumed rolled up through every '
                        'parent, from the project down to the individual BOQ item. Each '
                        'level closes with its own subtotal.'),
        'icon': 'solar:sort-by-time-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + STRUCTURE + ['include_unposted', 'search'],
    },
    {
        'slug': 'project-progress',
        'group': 'execution', 'default_days': 365,
        'title': 'Physical & Financial Progress',
        'subtitle': 'Measured output against money spent',
        'description': ('Physical progress from site measurement and daily progress '
                        'reports against financial progress on a cost-to-cost basis — '
                        'with milestone status, schedule variance and the S-curve the '
                        'two trace together.'),
        'icon': 'solar:chart-square-broken', 'orientation': 'landscape',
        'filters': ['project_required'] + PERIOD + STRUCTURE,
    },
    {
        'slug': 'project-scorecard',
        'group': 'execution',
        'title': 'Project Scorecard',
        'subtitle': 'The executive one-pager',
        'description': ('One page for one project: contract and revised value, certified '
                        'and recognised, cost and margin, percent complete, CPI and SPI, '
                        'open commitments, WIP and retention — with the charts, the open '
                        'risks and the milestones coming up.'),
        'icon': 'solar:medal-ribbons-star-broken', 'orientation': 'portrait',
        'filters': ['project_required'] + ['as_of_date'],
    },
]

DEFAULT_WINDOW_DAYS = 90
WINDOW_DAYS = {report['slug']: report.get('default_days', DEFAULT_WINDOW_DAYS)
               for report in REPORTS}


def window_days(slug):
    return WINDOW_DAYS.get(slug, DEFAULT_WINDOW_DAYS)


def _dated(report, definition):
    """Turn ``default_days`` into concrete date defaults so the hub's pickers
    open showing the period the report will actually cover."""
    if definition['key'] not in ('date_from', 'date_to'):
        return definition
    today = date.today()
    value = today if definition['key'] == 'date_to' else today - timedelta(
        days=window_days(report['slug']))
    return {**definition, 'default': value.isoformat()}


def catalogue():
    """Groups with their reports attached, ready for the hub to render."""
    by_group = {}
    for report in REPORTS:
        by_group.setdefault(report['group'], []).append({
            **report,
            'financial': report.get('financial', False),
            'filters': [_dated(report, FILTER_DEFINITIONS[name]) for name in report['filters']
                        if name in FILTER_DEFINITIONS],
        })
    return [
        {**group, 'reports': by_group.get(group['key'], [])}
        for group in GROUPS
    ]
