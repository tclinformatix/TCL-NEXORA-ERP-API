"""
The production report catalogue — one declaration per report.

The frontend hub renders the category nav, the report cards and each report's filter panel from this
registry, so adding a report is a backend-only change plus its report folder. Mirrors
``sales.reports.catalogue.registry``. ``company_id`` is implicit on every report and always required.
"""

GROUPS = [
    {'key': 'orders', 'label': 'Orders & Output',
     'description': 'What was planned, what came off the line, and how much of it.',
     'icon': 'solar:clipboard-list-broken'},
    {'key': 'cost', 'label': 'Cost & Variance',
     'description': 'What production cost against standard, by unit, component and cause.',
     'icon': 'solar:calculator-minimalistic-broken'},
    {'key': 'ledger', 'label': 'WIP, Absorption & Plant P&L',
     'description': 'Work in progress, conversion absorbed against spend, and the plants as profit centers.',
     'icon': 'solar:chart-square-broken'},
    {'key': 'capacity', 'label': 'Capacity',
     'description': 'How much of each work center\'s available time was used.',
     'icon': 'solar:stopwatch-broken'},
]

# ``source`` names a key in the catalogue/utils payload; ``remote``/``lookupPath`` names an action under
# reports/lookups/.
FILTER_DEFINITIONS = {
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'item': {'key': 'item', 'label': 'Product', 'type': 'select', 'remote': True,
             'lookupPath': 'producible-items', 'placeholder': 'All Products'},
    'warehouse': {'key': 'warehouse', 'label': 'Plant Store', 'type': 'select', 'remote': True,
                  'lookupPath': 'warehouses', 'placeholder': 'All Stores'},
    'work_center': {'key': 'work_center', 'label': 'Work Center', 'type': 'select', 'remote': True,
                    'lookupPath': 'work-centers', 'placeholder': 'All Work Centers'},
    'production_order': {'key': 'production_order', 'label': 'Production Order', 'type': 'select',
                         'remote': True, 'lookupPath': 'production-orders', 'placeholder': 'All Orders'},
    'order_status': {'key': 'order_status', 'label': 'Status', 'type': 'select',
                     'source': 'order_statuses', 'placeholder': 'All Statuses'},
    'order_source': {'key': 'order_source', 'label': 'Source', 'type': 'select',
                     'source': 'order_sources', 'placeholder': 'All Sources'},
    'output_role': {'key': 'output_role', 'label': 'Output', 'type': 'select',
                    'source': 'output_roles', 'placeholder': 'All Outputs'},
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Item'},
    'include_unposted': {'key': 'include_unposted', 'label': 'Include vouchers awaiting posting (provisional)',
                         'type': 'boolean', 'default': False},
}

PERIOD = ['date_from', 'date_to']

REPORTS = [
    {
        'slug': 'production-order-register',
        'group': 'orders',
        'title': 'Production Order Register',
        'subtitle': 'Every order planned to start in the period',
        'description': 'Orders by planned start: product, quantity planned and received, yield, standard cost, '
                       'status and what raised them (sales order, project, MRP).',
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['item', 'warehouse', 'order_status', 'order_source'],
    },
    {
        'slug': 'production-output',
        'group': 'orders',
        'title': 'Production Output',
        'subtitle': 'What came off the line, at standard',
        'description': 'Posted production receipts in the period — main product, co-products, by-products and '
                       'scrap — at the standard value they went into stock at.',
        'icon': 'solar:box-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['item', 'output_role'],
    },
    {
        'slug': 'production-yield',
        'group': 'orders',
        'title': 'Yield',
        'subtitle': 'Received against planned, order by order',
        'description': 'Orders completed in the period: main-product yield, co-/by-products and scrap against '
                       'plan, and the yield variance on the cost sheet.',
        'icon': 'solar:graph-up-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['item'],
    },
    {
        'slug': 'material-consumption',
        'group': 'cost',
        'title': 'Material Consumption vs BOM',
        'subtitle': 'Standard quantity for the output against what was issued',
        'description': 'For orders completed in the period, every component\'s standard quantity for the output '
                       'received against the net quantity issued, with usage and price variance.',
        'icon': 'solar:layers-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['item', 'production_order'],
    },
    {
        'slug': 'cost-per-unit',
        'group': 'cost',
        'title': 'Cost per Unit',
        'subtitle': 'Standard against actual, by order, product or month',
        'description': 'Orders closed in the period: standard and actual cost per unit of the main product, and '
                       'the variance split into usage, price, conversion and yield.',
        'icon': 'solar:tag-price-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['item', 'group_by'],
    },
    {
        'slug': 'wip-balance',
        'group': 'ledger',
        'title': 'WIP Balance',
        'subtitle': 'Work in progress by order, tied to the ledger',
        'description': 'Each open order\'s WIP as at a date — material issued plus conversion absorbed, less '
                       'output received and variance cleared — tied out to the WIP account.',
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'item', 'include_unposted'],
    },
    {
        'slug': 'absorption-vs-actual',
        'group': 'ledger',
        'title': 'Absorption vs Actual',
        'subtitle': 'Over- and under-absorbed conversion by plant',
        'description': 'Labour, machine and overhead the rates charged to WIP against the plants\' actual spend, '
                       'per plant cost center — the figures an overhead true-up would post.',
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': PERIOD,
    },
    {
        'slug': 'plant-pnl',
        'group': 'ledger',
        'title': 'Plant Notional P&L',
        'subtitle': 'Each plant as a profit center',
        'description': 'Revenue, internal transfers to own projects at memo value, and expense on the plants\' '
                       'cost centers, with notional profit and margin.',
        'icon': 'solar:buildings-3-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['include_unposted'],
    },
    {
        'slug': 'work-center-utilisation',
        'group': 'capacity',
        'title': 'Work-Center Utilisation',
        'subtitle': 'Hours used against hours available',
        'description': 'Logged hours against available hours (hours per day × each work center\'s working days), '
                       'with output and conversion absorbed.',
        'icon': 'solar:stopwatch-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['work_center'],
    },
]


def catalogue():
    """Groups with their reports attached, ready for the hub to render."""
    by_group = {}
    for report in REPORTS:
        by_group.setdefault(report['group'], []).append({
            **report,
            'filters': [FILTER_DEFINITIONS[name] for name in report['filters'] if name in FILTER_DEFINITIONS],
        })
    return [{**group, 'reports': by_group.get(group['key'], [])} for group in GROUPS]
