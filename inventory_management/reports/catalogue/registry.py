"""
The inventory report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the category
nav, the report cards and each report's filter panel from what it finds here, so
adding a report is a backend-only change plus its report folder.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and always required.
"""

GROUPS = [
    {'key': 'position', 'label': 'Position & Valuation',
     'description': 'What you hold and what it is worth, as at today.',
     'icon': 'solar:box-minimalistic-broken'},
    {'key': 'movement', 'label': 'Movement & Activity',
     'description': 'What moved over a period, and where it came from or went.',
     'icon': 'solar:transfer-horizontal-broken'},
    {'key': 'control', 'label': 'Control & Exception',
     'description': 'What needs attention — shortages, ageing, variance and quality.',
     'icon': 'solar:shield-warning-broken'},
    {'key': 'analysis', 'label': 'Analysis & Financial',
     'description': 'Classification, efficiency and the tie-out to the general ledger.',
     'icon': 'solar:chart-square-broken'},
    {'key': 'masters', 'label': 'Masters & Setup',
     'description': 'Reference data configured for the company: units of measure, item catalogue and storage locations.',
     'icon': 'solar:widget-broken'},
]

# Reusable filter descriptors. ``source`` names a key in the utils payload.
FILTER_DEFINITIONS = {
    'project': {'key': 'project', 'label': 'Project', 'type': 'select',
                'source': 'projects', 'placeholder': 'All projects'},
    'warehouse': {'key': 'warehouse', 'label': 'Warehouse', 'type': 'select',
                  'source': 'warehouses', 'placeholder': 'All warehouses'},
    'category': {'key': 'category', 'label': 'Item Category', 'type': 'select',
                 'source': 'categories', 'placeholder': 'All categories'},
    'stock_status': {'key': 'stock_status', 'label': 'Stock Status', 'type': 'select',
                     'source': 'stock_statuses', 'placeholder': 'All statuses'},
    'search': {'key': 'search', 'label': 'Item Search', 'type': 'text',
               'placeholder': 'Item name or SKU'},
    'include_zero': {'key': 'include_zero', 'label': 'Include zero-stock rows',
                     'type': 'boolean', 'default': False},
    'include_covered': {'key': 'include_covered', 'label': 'Include items above minimum',
                        'type': 'boolean', 'default': False},
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'item': {'key': 'item', 'label': 'Item', 'type': 'select', 'source': 'items',
             'placeholder': 'Select an item…', 'required': True},
    'movement_type': {'key': 'movement_type', 'label': 'Movement Type', 'type': 'select',
                      'source': 'movement_types', 'placeholder': 'All movement types'},
    'exclude_reversals': {'key': 'exclude_reversals', 'label': 'Exclude reversal entries',
                          'type': 'boolean', 'default': False},
    'grn_status': {'key': 'grn_status', 'label': 'GRN Status', 'type': 'select',
                   'source': 'grn_statuses', 'placeholder': 'All statuses'},
    'transfer_status': {'key': 'transfer_status', 'label': 'Transfer Status', 'type': 'select',
                        'source': 'transfer_statuses', 'placeholder': 'All statuses'},
    'adjustment_status': {'key': 'adjustment_status', 'label': 'Adjustment Status', 'type': 'select',
                          'source': 'adjustment_statuses', 'placeholder': 'All statuses'},
    'reason_code': {'key': 'reason_code', 'label': 'Adjustment Reason', 'type': 'select',
                    'source': 'adjustment_reasons', 'placeholder': 'All reasons'},
    'count_status': {'key': 'count_status', 'label': 'Count Status', 'type': 'select',
                     'source': 'count_statuses', 'placeholder': 'All statuses'},
    'qc_status': {'key': 'qc_status', 'label': 'QC Status', 'type': 'select',
                  'source': 'qc_statuses', 'placeholder': 'All statuses'},
    'disposition': {'key': 'disposition', 'label': 'QC Disposition', 'type': 'select',
                    'source': 'qc_dispositions', 'placeholder': 'All dispositions'},
    'serial_status': {'key': 'serial_status', 'label': 'Serial Status', 'type': 'select',
                      'source': 'serial_statuses', 'placeholder': 'All statuses'},
    'reservation_status': {'key': 'reservation_status', 'label': 'Reservation Status',
                           'type': 'select', 'source': 'reservation_statuses',
                           'placeholder': 'Active only'},
    'search_name': {'key': 'search_name', 'label': 'Search', 'type': 'text',
                    'placeholder': 'Name or code'},
}

PERIOD = ['date_from', 'date_to']

REPORTS = [
    {
        'slug': 'stock-on-hand',
        'group': 'position',
        'title': 'Stock on Hand',
        'subtitle': 'Stock Status',
        'description': ('Current on-hand by item, warehouse, bin, batch and quality status, '
                        'with reserved quantity and available-to-promise.'),
        'icon': 'solar:box-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'stock_status', 'search', 'include_zero'],
    },
    {
        'slug': 'valuation',
        'group': 'position',
        'title': 'Inventory Valuation',
        'subtitle': 'What the stock is worth',
        'description': ('Carried value by item, category, warehouse and valuation basis, '
                        'with each line\'s share of total inventory value.'),
        'icon': 'solar:tag-price-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'stock_status', 'search'],
    },
    {
        'slug': 'ageing',
        'group': 'position',
        'title': 'Stock Ageing',
        'subtitle': 'Value at risk by age',
        'description': ('How long stock has been held, bucketed 0–30 / 31–60 / 61–90 / 90+ days, '
                        'with the ageing profile of each warehouse.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'stock_status', 'search'],
    },
    {
        'slug': 'warehouse-distribution',
        'group': 'position',
        'title': 'Warehouse & Bin Distribution',
        'subtitle': 'Where the stock sits',
        'description': ('Stock spread across warehouses, types and bins, exposing value still '
                        'held in the un-binned default bucket.'),
        'icon': 'solar:warehouse-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'stock_status'],
    },

    # ── Group B — Movement & Activity ───────────────────────────────────────
    {
        'slug': 'stock-summary',
        'group': 'movement',
        'title': 'Stock Summary',
        'subtitle': 'Opening → Closing',
        'description': ('The core movement report: opening balance, receipts, issues, transfers '
                        'and adjustments, reconciled to the closing balance for every item.'),
        'icon': 'solar:documents-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['project', 'warehouse', 'category', 'search'],
    },
    {
        'slug': 'ledger-register',
        'group': 'movement',
        'title': 'Stock Ledger Register',
        'subtitle': 'Line-by-line audit trail',
        'description': ('Every movement with its source document, quality bucket, cost, running '
                        'balance and the GL voucher it posted to.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'movement_type', 'stock_status',
                             'search', 'exclude_reversals'],
    },
    {
        'slug': 'stock-card',
        'group': 'movement',
        'title': 'Item Stock Card',
        'subtitle': 'Bin card for one item',
        'description': ('The classic store ledger for a single item: every movement in date order '
                        'with a running balance and the item\'s master data.'),
        'icon': 'solar:notebook-broken',
        'orientation': 'portrait',
        'filters': ['item'] + PERIOD + ['warehouse'],
    },
    {
        'slug': 'consumption',
        'group': 'movement',
        'title': 'Material Consumption',
        'subtitle': 'Where material went',
        'description': ('Approved material issues by project, cost centre and item, split by the '
                        'GL treatment applied — WIP, Direct Cost or COGS.'),
        'icon': 'solar:inbox-out-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'search'],
    },
    {
        'slug': 'grn-register',
        'group': 'movement',
        'title': 'Goods Receipt Register',
        'subtitle': 'With landed cost',
        'description': ('What was received, from which vendor and PO, with transport and handling '
                        'allocated to give the landed unit cost.'),
        'icon': 'solar:inbox-in-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'grn_status', 'search'],
    },
    {
        'slug': 'transfer-register',
        'group': 'movement',
        'title': 'Stock Transfer Register',
        'subtitle': 'Movement between locations',
        'description': ('Inter-warehouse movement by route, with the requisition that authorised '
                        'each transfer into a project store.'),
        'icon': 'solar:transfer-horizontal-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'transfer_status', 'search'],
    },
    {
        'slug': 'adjustment-register',
        'group': 'movement',
        'title': 'Stock Adjustment & Write-off',
        'subtitle': 'Write-ons and write-offs',
        'description': ('Adjustments by reason and direction, the GL account each reason posts to, '
                        'and the net value impact on inventory.'),
        'icon': 'solar:pen-new-square-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'reason_code', 'adjustment_status', 'search'],
    },

    # ── Group C — Control & Exception ───────────────────────────────────────
    {
        'slug': 'reorder',
        'group': 'control',
        'title': 'Reorder & Below Minimum Stock',
        'subtitle': 'What to buy, and from whom',
        'description': ('Items at or below their minimum level measured against available-to-'
                        'promise, with suggested order quantity, preferred vendor and lead time.'),
        'icon': 'solar:cart-plus-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'search', 'include_covered'],
    },
    {
        'slug': 'dead-stock',
        'group': 'control',
        'title': 'Slow-moving & Dead Stock',
        'subtitle': 'Where capital is stuck',
        'description': ('Available stock classified by how long since it last moved, showing the '
                        'value locked in non-moving and dead lines.'),
        'icon': 'solar:snowflake-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'search'],
    },
    {
        'slug': 'count-variance',
        'group': 'control',
        'title': 'Physical Count Variance',
        'subtitle': 'Books against the floor',
        'description': ('Counted versus system quantity with the variance valued, the line-level '
                        'count accuracy rate, and the adjustment each variance was posted through.'),
        'icon': 'solar:clipboard-check-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'count_status', 'search'],
    },
    {
        'slug': 'qc-register',
        'group': 'control',
        'title': 'QC Inspection & Rejection',
        'subtitle': 'Incoming quality by vendor',
        'description': ('Inspection outcomes with rejection rate by vendor, category and defect '
                        'reason, and the disposition each rejection was settled under.'),
        'icon': 'solar:verified-check-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'qc_status', 'disposition', 'search'],
    },
    {
        'slug': 'batch-expiry',
        'group': 'control',
        'title': 'Batch Expiry & Traceability',
        'subtitle': 'What expires when',
        'description': ('Batch-tracked stock bucketed by time to expiry across every quality '
                        'status, with the value already expired or falling due.'),
        'icon': 'solar:calendar-mark-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'warehouse', 'category', 'stock_status', 'search'],
    },
    {
        'slug': 'serial-register',
        'group': 'control',
        'title': 'Serial Number Register',
        'subtitle': 'Where every unit is',
        'description': ('Every serial-tracked unit with its status, current location and the '
                        'receipt and issue movements it rode on.'),
        'icon': 'solar:qr-code-broken',
        'orientation': 'portrait',
        'filters': ['category', 'serial_status', 'search'],
    },
    {
        'slug': 'reserved-stock',
        'group': 'control',
        'title': 'Reserved & Committed Stock',
        'subtitle': 'Promised but not withdrawn',
        'description': ('Active reservations with the demand document behind each, their age, and '
                        'the value sterilised by reservations nobody has closed.'),
        'icon': 'solar:lock-keyhole-broken',
        'orientation': 'landscape',
        'filters': ['warehouse', 'category', 'reservation_status', 'search'],
    },

    # ── Group D — Analysis & Financial ──────────────────────────────────────
    {
        'slug': 'abc-analysis',
        'group': 'analysis',
        'title': 'ABC Analysis (Pareto)',
        'subtitle': 'Which items drive the spend',
        'description': ('Items ranked by consumption value with the cumulative Pareto curve and '
                        'A / B / C classes, so control effort goes where the value is.'),
        'icon': 'solar:ranking-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'search'],
    },
    {
        'slug': 'turnover',
        'group': 'analysis',
        'title': 'Turnover & Days on Hand',
        'subtitle': 'How fast stock cycles',
        'description': ('Turnover ratio and days of cover per item and category, stated both for '
                        'the period and annualised, with a movement rating.'),
        'icon': 'solar:refresh-circle-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['warehouse', 'category', 'search'],
    },
    {
        'slug': 'gl-reconciliation',
        'group': 'analysis',
        'title': 'Inventory GL Reconciliation',
        'subtitle': 'Three-way tie-out',
        'description': ('Stock ledger against the balance cache and the general ledger, with every '
                        'variance decomposed to the documents behind it and the residual stated.'),
        'icon': 'solar:scale-broken',
        'orientation': 'portrait',
        'filters': ['as_of_date', 'warehouse'],
    },

    # ── Group E — Masters & Setup ───────────────────────────────────────────
    {
        'slug': 'uom',
        'group': 'masters',
        'title': 'Units of Measure',
        'subtitle': 'What quantities are measured in',
        'description': ('Every unit of measure configured for the company, how it is used across '
                        'the item catalogue, and the conversion rules defined between units.'),
        'icon': 'solar:ruler-broken',
        'orientation': 'portrait',
        'filters': ['search_name'],
    },
    {
        'slug': 'item-category',
        'group': 'masters',
        'title': 'Item Categories',
        'subtitle': 'Top-level classification',
        'description': ('Every item category configured for the company, its place in the parent/'
                        'child hierarchy, valuation method and GL account wiring.'),
        'icon': 'solar:folder-broken',
        'orientation': 'portrait',
        'filters': ['search_name'],
    },
    {
        'slug': 'item-subcategory',
        'group': 'masters',
        'title': 'Item Sub-Categories',
        'subtitle': 'Second-level classification',
        'description': ('Every item sub-category configured for the company and the parent category '
                        'it belongs to, with the number of items catalogued under each.'),
        'icon': 'solar:folder-open-broken',
        'orientation': 'portrait',
        'filters': ['category', 'search_name'],
    },
    {
        'slug': 'item-master',
        'group': 'masters',
        'title': 'Item Catalogue',
        'subtitle': 'The full item master',
        'description': ('Every item catalogued for the company — classification, units of measure, '
                        'tracking flags, stock policy and physical attributes.'),
        'icon': 'solar:box-minimalistic-broken',
        'orientation': 'portrait',
        'filters': ['category', 'search'],
    },
    {
        'slug': 'warehouse',
        'group': 'masters',
        'title': 'Warehouses',
        'subtitle': 'Storage locations',
        'description': ('Every warehouse configured for the company, its type, the project or cost '
                        'centre it belongs to, and how many bins it has.'),
        'icon': 'solar:warehouse-broken',
        'orientation': 'portrait',
        'filters': ['search_name'],
    },
    {
        'slug': 'bin',
        'group': 'masters',
        'title': 'Bin Locations',
        'subtitle': 'Where stock sits within a warehouse',
        'description': ('Every bin location configured for the company, grouped by the warehouse '
                        'that holds it.'),
        'icon': 'solar:box-broken',
        'orientation': 'portrait',
        'filters': ['warehouse', 'search_name'],
    },
]


def catalogue():
    """Groups with their reports attached, ready for the hub to render."""
    by_group = {}
    for report in REPORTS:
        by_group.setdefault(report['group'], []).append({
            **report,
            'filters': [FILTER_DEFINITIONS[name] for name in report['filters']
                        if name in FILTER_DEFINITIONS],
        })
    return [
        {**group, 'reports': by_group.get(group['key'], [])}
        for group in GROUPS
    ]
