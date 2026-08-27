"""
The requisition report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the category
nav, the report cards and each report's filter panel from what it finds here,
so adding a report is a backend-only change plus its report folder. Mirrors
``inventory_management.reports.catalogue.registry``.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and always required.

``default_days`` is the period a dated report covers when the user has not
picked dates. It is the single source of truth for that window: :func:`catalogue`
turns it into concrete ``date_from`` / ``date_to`` defaults so the hub's date
pickers show the period up front, and each report's utils reads the same number
through :func:`window_days` for its own fallback.
"""

from datetime import date, timedelta

GROUPS = [
    {'key': 'register', 'label': 'Registers & Documents',
     'description': 'The requisition record itself — headers, lines and the register auditors ask for.',
     'icon': 'solar:clipboard-list-broken'},
    {'key': 'workflow', 'label': 'Approval & Workflow',
     'description': 'Where a requisition sits in approval, how long it took, and what was rejected or is overdue.',
     'icon': 'solar:checklist-minimalistic-broken'},
    {'key': 'budget', 'label': 'Budget & BOQ Control',
     'description': 'Requisitioned quantity against the approved budget, and what falls outside it.',
     'icon': 'solar:wallet-money-broken'},
    {'key': 'procurement', 'label': 'Fulfilment & Procurement',
     'description': 'What has been ordered, received, issued or transferred — and what is still owed.',
     'icon': 'solar:delivery-broken'},
    {'key': 'analysis', 'label': 'Analysis & Trends',
     'description': 'Spend, ranking and volume over time, by project, item and requester.',
     'icon': 'solar:chart-square-broken'},
]

# Reusable filter descriptors. ``source`` names a key in the utils payload.
FILTER_DEFINITIONS = {
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'date_basis': {'key': 'date_basis', 'label': 'Date Basis', 'type': 'select',
                   'source': 'date_bases', 'placeholder': 'Created Date'},
    'project': {'key': 'project', 'label': 'Project', 'type': 'select',
                'remote': True, 'lookupPath': 'projects', 'placeholder': 'All Projects'},
    'project_work': {'key': 'project_work', 'label': 'Division / Project Work', 'type': 'select',
                      'source': 'project_works', 'placeholder': 'All Divisions', 'dependsOn': 'project'},
    'cost_center': {'key': 'cost_center', 'label': 'Cost Center', 'type': 'select',
                     'source': 'cost_centers', 'placeholder': 'All Cost Centers', 'dependsOn': 'project'},
    'store': {'key': 'store', 'label': 'Store', 'type': 'select',
              'source': 'stores', 'placeholder': 'All Stores'},
    'item': {'key': 'item', 'label': 'Item', 'type': 'select',
             'remote': True, 'lookupPath': 'items-hierarchical',
             'placeholder': 'Search Category -> Sub-Category -> Item…', 'required': True},
    'item_category': {'key': 'item_category', 'label': 'Item Category', 'type': 'select',
                       'source': 'item_categories', 'placeholder': 'All Categories'},
    'reg_item_category': {'key': 'item_category', 'label': 'Item Category', 'type': 'select',
                           'remote': True, 'lookupPath': 'item-categories', 'placeholder': 'All Categories'},
    'reg_item_subcategory': {'key': 'item_subcategory', 'label': 'Item Sub-Category', 'type': 'select',
                              'remote': True, 'lookupPath': 'item-subcategories',
                              'placeholder': 'All Sub-Categories',
                              'dependsOn': 'item_category', 'dependsOnParam': 'category'},
    'reg_item': {'key': 'item', 'label': 'Item', 'type': 'select',
                 'remote': True, 'lookupPath': 'items', 'placeholder': 'All Items',
                 'dependsOn': 'item_subcategory', 'dependsOnParam': 'sub_category'},
    'item_type': {'key': 'item_type', 'label': 'Item Type', 'type': 'select',
                   'source': 'item_types', 'placeholder': 'All Types'},
    'status': {'key': 'status', 'label': 'Status', 'type': 'select',
               'source': 'statuses', 'placeholder': 'All Statuses'},
    'priority': {'key': 'priority', 'label': 'Priority', 'type': 'select',
                 'source': 'priorities', 'placeholder': 'All Priorities'},
    'requester': {'key': 'requester', 'label': 'Requester', 'type': 'select',
                  'remote': True, 'lookupPath': 'employees', 'placeholder': 'All Requesters'},
    'approver': {'key': 'approver', 'label': 'Approver', 'type': 'select',
                 'remote': True, 'lookupPath': 'employees', 'placeholder': 'All Approvers'},
    'order_status': {'key': 'order_status', 'label': 'Order Status', 'type': 'select',
                      'source': 'order_statuses', 'placeholder': 'All Statuses'},
    'receive_status': {'key': 'receive_status', 'label': 'Receive Status', 'type': 'select',
                        'source': 'receive_statuses', 'placeholder': 'All Statuses'},
    'issue_status': {'key': 'issue_status', 'label': 'Issue Status', 'type': 'select',
                      'source': 'issue_statuses', 'placeholder': 'All Statuses'},
    'transfer_status': {'key': 'transfer_status', 'label': 'Transfer Status', 'type': 'select',
                         'source': 'transfer_statuses', 'placeholder': 'All Statuses'},
    'approval_status': {'key': 'approval_status', 'label': 'Approval Status', 'type': 'select',
                         'source': 'approval_statuses', 'placeholder': 'All Statuses'},
    'po_status': {'key': 'po_status', 'label': 'PO Status', 'type': 'select',
                  'source': 'po_statuses', 'placeholder': 'All Statuses'},
    'vendor': {'key': 'vendor', 'label': 'Vendor', 'type': 'select',
               'source': 'vendors', 'placeholder': 'All Vendors'},
    'over_budget_only': {'key': 'over_budget_only', 'label': 'Over-budget lines only',
                          'type': 'boolean', 'default': False},
    'include_draft': {'key': 'include_draft', 'label': 'Include draft requisitions',
                       'type': 'boolean', 'default': False},
    'unfulfilled_only': {'key': 'unfulfilled_only', 'label': 'Unfulfilled only',
                          'type': 'boolean', 'default': False},
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Project ▸ Date ▸ Requisition'},
    'period': {'key': 'period', 'label': 'Period', 'type': 'select',
               'source': 'periods', 'placeholder': 'Month'},
    'search': {'key': 'search', 'label': 'Search', 'type': 'text',
               'placeholder': 'Requisition no or remarks'},
}

PERIOD = ['date_from', 'date_to', 'date_basis']

REPORTS = [
    # ── Group A — Registers & Documents ─────────────────────────────────────
    {
        'slug': 'requisition-register',
        'default_days': 30,
        'group': 'register',
        'title': 'Requisition Register',
        'subtitle': 'Project ▸ Date ▸ Requisition',
        'description': ('The flagship register: every requisitioned line grouped by project, date '
                        'and requisition, with budget, quantity and value — and every applied filter '
                        'stated up front.'),
        'icon': 'solar:document-text-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'cost_center', 'status', 'priority', 'item_type', 'requester',
                             'reg_item_category', 'reg_item_subcategory', 'reg_item',
                             'include_draft', 'group_by', 'search'],
    },
    {
        'slug': 'line-item-register',
        'default_days': 30,
        'group': 'register',
        'title': 'Requisition Line Item Register',
        'subtitle': 'One row per line — the Excel workhorse',
        'description': ('Every requisition line, flat, with full budget snapshot and all four '
                        'fulfilment quantities — built for pivoting in Excel.'),
        'icon': 'solar:list-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'cost_center', 'item_category', 'item_type', 'status',
                             'include_draft', 'search'],
    },
    {
        'slug': 'header-summary',
        'default_days': 30,
        'group': 'register',
        'title': 'Requisition Summary Register',
        'subtitle': 'One row per requisition',
        'description': ('Header-level register — dates, project, requester, priority, status, line '
                        'count, value, fulfilment and linked PO numbers.'),
        'icon': 'solar:documents-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'cost_center', 'status', 'priority', 'requester',
                             'include_draft', 'search'],
    },

    # ── Group B — Approval & Workflow ───────────────────────────────────────
    {
        'slug': 'approval-status',
        'group': 'workflow',
        'title': 'Requisition Approval Status',
        'subtitle': 'Who each requisition is sitting with',
        'description': ('Every submitted requisition awaiting a decision — current layer, approver '
                        'and how long it has been pending, bucketed by age.'),
        'icon': 'solar:hourglass-line-broken',
        'orientation': 'landscape',
        'filters': ['project', 'approver'],
    },
    {
        'slug': 'approval-tat',
        'default_days': 90,
        'group': 'workflow',
        'title': 'Approval Cycle Time (TAT)',
        'subtitle': 'How long approval actually takes',
        'description': ('Turnaround time from submission to approval, per requisition and per layer, '
                        'with averages and worst cases by project and approver.'),
        'icon': 'solar:stopwatch-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'approver'],
    },
    {
        'slug': 'rejected-register',
        'default_days': 90,
        'group': 'workflow',
        'title': 'Rejected Requisition Register',
        'subtitle': 'What was turned back, and why',
        'description': ('Every rejected requisition with who rejected it, the stated reason, value '
                        'forgone, and whether it was subsequently reopened and resubmitted.'),
        'icon': 'solar:close-circle-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'requester', 'search'],
    },
    {
        'slug': 'overdue',
        'group': 'workflow',
        'title': 'Overdue & Pending Delivery',
        'subtitle': 'Past required-by and still open',
        'description': ('Requisitions whose required-by date has passed without full delivery — days '
                        'overdue, aging buckets and value at risk.'),
        'icon': 'solar:danger-triangle-broken',
        'orientation': 'landscape',
        'filters': ['project', 'cost_center', 'requester'],
    },

    # ── Group C — Budget & BOQ Control ──────────────────────────────────────
    {
        'slug': 'budget-utilisation',
        'group': 'budget',
        'title': 'Budget vs Requisition (BOQ Utilisation)',
        'subtitle': 'Project ▸ Division',
        'description': ('Every BOQ budget line against what has been requisitioned — planned, '
                        'committed, available and % utilised, split by commitment status.'),
        'icon': 'solar:pie-chart-2-broken',
        'orientation': 'landscape',
        'filters': ['project', 'project_work', 'over_budget_only'],
    },
    {
        'slug': 'over-budget',
        'default_days': 90,
        'group': 'budget',
        'title': 'Over-Budget Exception',
        'subtitle': 'Lines that exceed their BOQ allowance',
        'description': ('Requisition lines committed beyond the remaining budget quantity — excess '
                        'qty and value, and who requisitioned it. A warning, not a block.'),
        'icon': 'solar:danger-circle-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'requester'],
    },
    {
        'slug': 'general-items',
        'default_days': 90,
        'group': 'budget',
        'title': 'General (Non-Budgeted) Items',
        'subtitle': 'Overhead spend outside the BOQ',
        'description': ('Requisitioned items that never touch a BOQ budget line — overhead, mess and '
                        'incidental spend, by project and item category.'),
        'icon': 'solar:box-minimalistic-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'item_category', 'search'],
    },

    # ── Group D — Fulfilment & Procurement ──────────────────────────────────
    {
        'slug': 'fulfilment-status',
        'default_days': 90,
        'group': 'procurement',
        'title': 'Requisition Fulfilment Status',
        'subtitle': 'Ordered ▸ Received ▸ Issued ▸ Transferred',
        'description': ('Every line against all four fulfilment axes, with pending quantity on each '
                        'and how much of the demand has genuinely been delivered.'),
        'icon': 'solar:box-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'order_status', 'receive_status', 'issue_status',
                             'transfer_status', 'unfulfilled_only'],
    },
    {
        'slug': 'po-traceability',
        'default_days': 90,
        'group': 'procurement',
        'title': 'Requisition → Purchase Order Traceability',
        'subtitle': 'Line ▸ Raise ▸ PO ▸ Vendor',
        'description': ('Every requisition line traced to the purchase order raised for it, the '
                        'vendor and PO status, with in-flight POs flagged separately from committed '
                        'ones.'),
        'icon': 'solar:routing-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'po_status', 'vendor'],
    },
    {
        'slug': 'pending-procurement',
        'group': 'procurement',
        'title': 'Pending Procurement (Not Yet Ordered)',
        'subtitle': 'What buying still owes',
        'description': ('Approved lines with no covering purchase order — pending quantity, estimated '
                        'commitment value, and how long each has been waiting.'),
        'icon': 'solar:cart-large-broken',
        'orientation': 'landscape',
        'filters': ['project', 'item_category'],
    },

    # ── Group E — Analysis & Trends ─────────────────────────────────────────
    {
        'slug': 'spend-analysis',
        'default_days': 90,
        'group': 'analysis',
        'title': 'Requisition Spend Analysis',
        'subtitle': 'By project, cost centre, category and type',
        'description': ('Requisitioned value broken down by project, cost centre, item category and '
                        'item type, with each slice\'s share of total spend.'),
        'icon': 'solar:graph-new-up-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'cost_center'],
    },
    {
        'slug': 'top-items',
        'default_days': 365,
        'group': 'analysis',
        'title': 'Top Requisitioned Items (Pareto)',
        'subtitle': 'Which items drive the spend',
        'description': ('Items ranked by requisitioned value with the cumulative Pareto curve and A / '
                        'B / C classes.'),
        'icon': 'solar:ranking-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'item_category'],
    },
    {
        'slug': 'trend',
        'default_days': 365,
        'group': 'analysis',
        'title': 'Requisition Trend',
        'subtitle': 'Volume and value over time',
        'description': ('Count and value per day / week / month, split by status, with approved '
                        'against rejected volume.'),
        'icon': 'solar:chart-2-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'period'],
    },
    {
        'slug': 'item-history',
        'default_days': 365,
        'group': 'analysis',
        'title': 'Item Requisition History',
        'subtitle': 'One item across every project',
        'description': ('Every requisition line for a single item — project, date, quantity, rate, '
                        'value, status and fulfilment.'),
        'icon': 'solar:history-broken',
        'orientation': 'portrait',
        'filters': ['project', 'item'] + PERIOD,
    },
    {
        'slug': 'requester-activity',
        'default_days': 180,
        'group': 'analysis',
        'title': 'Requester & Department Activity',
        'subtitle': 'Who is requisitioning, and how it resolves',
        'description': ('Volume and value by requester and department, with approval rate, rejection '
                        'rate and average turnaround time.'),
        'icon': 'solar:users-group-two-rounded-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['project', 'requester'],
    },
]


DEFAULT_WINDOW_DAYS = 30

WINDOW_DAYS = {report['slug']: report.get('default_days', DEFAULT_WINDOW_DAYS)
               for report in REPORTS}


def window_days(slug):
    """The period a report falls back to when no dates are supplied."""
    return WINDOW_DAYS.get(slug, DEFAULT_WINDOW_DAYS)


def _dated(report, definition):
    """
    Give ``date_from`` / ``date_to`` a concrete default for this report.

    Without it the hub renders empty date pickers while the backend quietly
    runs the report over its own default window — the parameters block then
    states a period the user never sees in the filters. Resolved per request
    so the window stays anchored to today.
    """
    if definition['key'] not in ('date_from', 'date_to'):
        return definition
    today = date.today()
    value = today if definition['key'] == 'date_to' else today - timedelta(days=window_days(report['slug']))
    return {**definition, 'default': value.isoformat()}


def catalogue():
    """Groups with their reports attached, ready for the hub to render."""
    by_group = {}
    for report in REPORTS:
        by_group.setdefault(report['group'], []).append({
            **report,
            'filters': [_dated(report, FILTER_DEFINITIONS[name]) for name in report['filters']
                        if name in FILTER_DEFINITIONS],
        })
    return [
        {**group, 'reports': by_group.get(group['key'], [])}
        for group in GROUPS
    ]
