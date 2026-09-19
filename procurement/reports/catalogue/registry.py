"""
The procurement report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the category
nav, the report cards and each report's filter panel from what it finds here,
so adding a report is a backend-only change plus its report folder. Mirrors
``requisition_management.reports.catalogue.registry`` /
``inventory_management.reports.catalogue.registry``.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is
implicit on every report and always required.
"""

GROUPS = [
    {'key': 'orders', 'label': 'Purchase Orders & Pipeline',
     'description': 'Where every PO and internal purchase request stands, and what it commits.',
     'icon': 'solar:cart-large-broken'},
    {'key': 'vendor', 'label': 'Vendors & Payables',
     'description': 'Who you buy from, how they perform, and what you still owe them.',
     'icon': 'solar:users-group-rounded-broken'},
    {'key': 'receiving', 'label': 'Receiving & Invoicing',
     'description': 'What has physically arrived against a PO, and how its cost reconciles to the bill.',
     'icon': 'solar:delivery-broken'},
    {'key': 'analysis', 'label': 'Spend & Analysis',
     'description': 'Where the money goes, ranked and trended.',
     'icon': 'solar:chart-square-broken'},
]

# Reusable filter descriptors. ``source`` names a key in the catalogue/utils
# payload; ``remote``/``lookupPath`` names an action under reports/lookups/.
FILTER_DEFINITIONS = {
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'date_basis': {'key': 'date_basis', 'label': 'Date Basis', 'type': 'select',
                   'source': 'date_bases', 'placeholder': 'Created Date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'vendor': {'key': 'vendor', 'label': 'Vendor', 'type': 'select',
               'remote': True, 'lookupPath': 'vendors', 'placeholder': 'All Vendors'},
    'project': {'key': 'project', 'label': 'Project', 'type': 'select',
                'remote': True, 'lookupPath': 'projects', 'placeholder': 'All Projects'},
    'cost_center': {'key': 'cost_center', 'label': 'Cost Center', 'type': 'select',
                     'source': 'cost_centers', 'placeholder': 'All Cost Centers', 'dependsOn': 'project'},
    'warehouse': {'key': 'warehouse', 'label': 'Warehouse', 'type': 'select',
                  'remote': True, 'lookupPath': 'warehouses', 'placeholder': 'All Warehouses'},
    'item': {'key': 'item', 'label': 'Item', 'type': 'select',
             'remote': True, 'lookupPath': 'items-hierarchical',
             'placeholder': 'Search Category -> Sub-Category -> Item…'},
    'item_required': {'key': 'item', 'label': 'Item', 'type': 'select',
                       'remote': True, 'lookupPath': 'items-hierarchical',
                       'placeholder': 'Search Category -> Sub-Category -> Item…', 'required': True},
    'item_category': {'key': 'item_category', 'label': 'Item Category', 'type': 'select',
                       'remote': True, 'lookupPath': 'item-categories', 'placeholder': 'All Categories'},
    'item_subcategory': {'key': 'item_subcategory', 'label': 'Item Sub-Category', 'type': 'select',
                          'remote': True, 'lookupPath': 'item-subcategories',
                          'placeholder': 'All Sub-Categories',
                          'dependsOn': 'item_category', 'dependsOnParam': 'category'},
    'purchase_order': {'key': 'purchase_order', 'label': 'Purchase Order', 'type': 'select',
                        'remote': True, 'lookupPath': 'purchase-orders', 'placeholder': 'All Purchase Orders'},
    'purchaser': {'key': 'purchaser', 'label': 'Purchaser', 'type': 'select',
                  'remote': True, 'lookupPath': 'employees', 'placeholder': 'All Purchasers'},
    'approver': {'key': 'approver', 'label': 'Approver', 'type': 'select',
                 'remote': True, 'lookupPath': 'employees', 'placeholder': 'All Approvers'},
    'status': {'key': 'status', 'label': 'PO Status', 'type': 'select',
               'source': 'po_statuses', 'placeholder': 'All Committed Statuses'},
    'raise_status': {'key': 'raise_status', 'label': 'Raise Status', 'type': 'select',
                      'source': 'raise_statuses', 'placeholder': 'All Statuses'},
    'grn_status': {'key': 'grn_status', 'label': 'GRN Status', 'type': 'select',
                   'source': 'grn_statuses', 'placeholder': 'All Statuses'},
    'bill_status': {'key': 'bill_status', 'label': 'Bill Status', 'type': 'select',
                    'source': 'bill_statuses', 'placeholder': 'All Statuses'},
    'match_status': {'key': 'match_status', 'label': 'Match Status', 'type': 'select',
                      'source': 'match_statuses', 'placeholder': 'All Statuses'},
    'approval_status': {'key': 'approval_status', 'label': 'Approval Status', 'type': 'select',
                         'source': 'approval_statuses', 'placeholder': 'All Statuses'},
    'include_in_flight': {'key': 'include_in_flight', 'label': 'Include draft / pending-approval POs',
                          'type': 'boolean', 'default': False},
    'unfulfilled_only': {'key': 'unfulfilled_only', 'label': 'Open lines only',
                          'type': 'boolean', 'default': False},
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Vendor ▸ PO ▸ Item'},
    'period': {'key': 'period', 'label': 'Period', 'type': 'select',
               'source': 'periods', 'placeholder': 'Month'},
    'search': {'key': 'search', 'label': 'Search', 'type': 'text',
               'placeholder': 'PO / GRN / Challan no'},
    # Multi-value (comma-separated ids) — the payables reports take several vendors / projects.
    'vendors': {'key': 'vendors', 'label': 'Vendors', 'type': 'multiselect',
                'source': 'vendor_options', 'placeholder': 'All vendors'},
    'projects': {'key': 'projects', 'label': 'Projects', 'type': 'multiselect',
                 'source': 'project_options', 'placeholder': 'All projects'},
    'item_categories': {'key': 'item_categories', 'label': 'Item Categories', 'type': 'multiselect',
                        'source': 'item_category_options', 'placeholder': 'All categories'},
    'vendor_required': {'key': 'vendor', 'label': 'Vendor', 'type': 'select', 'remote': True,
                        'lookupPath': 'vendors', 'placeholder': 'Pick a vendor', 'required': True},
    'bill_payment_status': {'key': 'bill_payment_status', 'label': 'Payment Status', 'type': 'select',
                            'source': 'bill_payment_statuses', 'placeholder': 'Paid, part-paid or open'},
    'include_closed': {'key': 'include_closed', 'label': 'Include fully used / refunded',
                       'type': 'boolean', 'default': False},
    'bill_search': {'key': 'search', 'label': 'Search', 'type': 'text',
                    'placeholder': 'Bill / invoice / PO no'},
}

PERIOD = ['date_from', 'date_to', 'date_basis']

REPORTS = [
    # ── Group A — Purchase Orders & Pipeline ────────────────────────────────
    {
        'slug': 'po-status',
        'group': 'orders',
        'title': 'PO Status & Fulfilment',
        'subtitle': 'Open ▸ Approved ▸ Partially Received ▸ Closed',
        'description': ('Every purchase order with its lifecycle status, vendor, expected delivery, '
                        'ordered/received/billed value and fill %, so buying always knows what is '
                        'still open.'),
        'icon': 'solar:document-text-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'status', 'include_in_flight', 'search'],
    },
    {
        'slug': 'po-line-register',
        'group': 'orders',
        'title': 'PO Line Item Register',
        'subtitle': 'One row per PO line — the Excel workhorse',
        'description': ('Every purchase order line, flat, with quantity ordered/received/billed/'
                        'pending and base-currency value — built for pivoting in Excel.'),
        'icon': 'solar:list-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'item_category', 'item_subcategory', 'item',
                             'status', 'group_by', 'search'],
    },
    {
        'slug': 'requisition-pipeline',
        'group': 'orders',
        'title': 'Requisition → PO Pipeline',
        'subtitle': 'Pending internal requests and where they sit',
        'description': ('Every requisition raised for purchase, by stage — pending, on RFQ, PO '
                        'created, PO approved — with age in stage, surfacing bottlenecks before an '
                        'approved requisition even becomes a PO.'),
        'icon': 'solar:routing-broken',
        'orientation': 'landscape',
        'filters': ['project', 'raise_status'],
    },
    {
        'slug': 'po-approval-status',
        'group': 'orders',
        'title': 'PO Approval Status & TAT',
        'subtitle': 'Who each PO is sitting with, and how long approval takes',
        'description': ('Every purchase order awaiting a decision — current layer, approver and '
                        'days pending — plus submission-to-approval turnaround time by approver.'),
        'icon': 'solar:stopwatch-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'approver', 'approval_status'],
    },
    {
        'slug': 'commitment',
        'group': 'orders',
        'title': 'Purchase Commitment',
        'subtitle': 'What has been committed, received and invoiced',
        'description': ('Financial commitment made via approved purchase orders — committed, '
                        'received-not-invoiced (GR-IR) and invoiced value — by vendor, project and '
                        'item category.'),
        'icon': 'solar:wallet-money-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'item_category'],
    },

    # ── Group B — Vendors & Payables ────────────────────────────────────────
    {
        'slug': 'vendor-purchase-history',
        'group': 'vendor',
        'title': 'Vendor Purchase History',
        'subtitle': 'Order values, quantities and frequency per vendor',
        'description': ('Total order value, line count, distinct items and average order value per '
                        'vendor, ranked by spend — with an item-level drill-down for a selected '
                        'vendor.'),
        'icon': 'solar:history-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'item_category'],
    },
    {
        'slug': 'vendor-performance',
        'group': 'vendor',
        'title': 'Vendor Performance',
        'subtitle': 'On-time delivery, lead time and rejection rate',
        'description': ('On-time delivery rate against the PO\'s expected delivery date, average '
                        'lead time from approval to receipt, and rejection rate from GRN and QC '
                        'data, per vendor.'),
        'icon': 'solar:medal-ribbon-star-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'item_category'],
    },
    {
        'slug': 'vendor-outstanding',
        'group': 'vendor',
        'title': 'Outstanding Vendor Balances',
        'subtitle': 'What is owed, and how old it is',
        'description': ('Accounts-payable ageing per vendor — real AP from posted vendor bills, plus '
                        'GR-IR (received, not yet invoiced) — bucketed current / 1-30 / 31-60 / '
                        '61-90 / 90+ days.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'portrait',
        'filters': ['vendor', 'as_of_date'],
    },
    {
        'slug': 'vendor-statement',
        'group': 'vendor',
        'title': 'Vendor Statement of Account',
        'subtitle': 'Bills, payments, credits — running balance',
        'description': ('Per vendor: balance brought forward, every bill, payment, advance adjustment, '
                        'debit note and refund in the period with a running balance, and a tie-out '
                        'against open documents and the general ledger.'),
        'icon': 'solar:notebook-bookmark-broken',
        'orientation': 'landscape',
        'filters': ['date_from', 'date_to', 'vendors'],
    },
    {
        'slug': 'bill-payment-history',
        'group': 'vendor',
        'title': 'Bill-wise Payment History',
        'subtitle': 'Every bill and how it was paid',
        'description': ('Each posted bill with its payments (no, date, method, cheque), advance '
                        'adjustments, debit notes and what is still owed — for one, several or all '
                        'projects and items, with pro-rata attribution when scoped.'),
        'icon': 'solar:bill-check-broken',
        'orientation': 'landscape',
        'filters': ['date_from', 'date_to', 'vendors', 'projects', 'item_categories', 'item',
                    'purchase_order', 'bill_payment_status', 'bill_search'],
    },
    {
        'slug': 'delivery-bill-statement',
        'group': 'vendor',
        'title': 'Delivery-wise Bill Statement',
        'subtitle': 'The running-account (R/A) bill sheet',
        'description': ('For one vendor: every delivery (challan date/no, challan vs received qty), '
                        'billed up to previous / this period / up to date per item, advances, '
                        'payments and the outstanding — the paper R/A bill, generated.'),
        'icon': 'solar:delivery-broken',
        'orientation': 'landscape',
        'filters': ['date_from', 'date_to', 'vendor_required', 'purchase_order', 'projects',
                    'item_categories', 'item'],
    },
    {
        'slug': 'vendor-advance-register',
        'group': 'vendor',
        'title': 'Vendor Advance Register & Aging',
        'subtitle': 'Advances paid before billing, and how old they are',
        'description': ('Every advance and supplier credit with what has been adjusted or refunded, '
                        'the balance left, and its age — money a vendor holds that should come back '
                        'as goods or cash.'),
        'icon': 'solar:hand-money-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'vendors', 'projects', 'include_closed'],
    },
    {
        'slug': 'gr-ir-reconciliation',
        'group': 'vendor',
        'title': 'GR-IR Reconciliation',
        'subtitle': 'Received vs billed, per PO',
        'description': ('The goods-received-not-invoiced control: per vendor and PO, value received '
                        'vs billed and the balance still sitting in the GR-IR clearing account.'),
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': ['vendor', 'project'],
    },

    # ── Group C — Receiving & Invoicing ─────────────────────────────────────
    {
        'slug': 'goods-receipt',
        'group': 'receiving',
        'title': 'Goods Receipt vs Purchase Order',
        'subtitle': 'What arrived, against what was ordered',
        'description': ('Every GRN line against its purchase order — vendor, warehouse, ordered vs '
                        'received vs accepted vs rejected quantity, landed value and on-time flag.'),
        'icon': 'solar:box-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'warehouse', 'project', 'item_category', 'item_subcategory',
                             'item', 'grn_status'],
    },
    {
        'slug': 'delivery-challan',
        'group': 'receiving',
        'title': 'Delivery Challan List',
        'subtitle': 'Supplier delivery documents received',
        'description': ('Every goods receipt carrying a supplier challan number — challan and GRN '
                        'no, vendor, PO, warehouse, receive date, quantities and landed value.'),
        'icon': 'solar:clipboard-check-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'warehouse', 'grn_status', 'search'],
    },
    {
        'slug': 'open-deliveries',
        'group': 'receiving',
        'title': 'Open Deliveries & Delivery Forecast',
        'subtitle': 'What is still owed, and when it is due',
        'description': ('Purchase order lines not yet fully received, bucketed by expected delivery '
                        'date — overdue through 60+ days out — to align incoming volume with '
                        'warehouse capacity.'),
        'icon': 'solar:calendar-broken',
        'orientation': 'landscape',
        'filters': ['vendor', 'project', 'item_category'],
    },
    {
        'slug': 'price-variance',
        'group': 'receiving',
        'title': 'Purchase Price Variance (PPV)',
        'subtitle': 'PO price vs invoiced price',
        'description': ('Every vendor bill line\'s invoiced unit price against its PO price, with '
                        'quantity variance and three-way-match status, flagged against the '
                        'configured price tolerance.'),
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'item', 'match_status', 'bill_status'],
    },

    # ── Group D — Spend & Analysis ───────────────────────────────────────────
    {
        'slug': 'spend-analysis',
        'group': 'analysis',
        'title': 'Purchase Spend Analysis',
        'subtitle': 'By category, vendor, project and cost centre',
        'description': ('Committed purchase spend split by item category, vendor, project and cost '
                        'centre, each with share of total, plus a monthly trend. Spend with no '
                        'requisition behind it is shown as a distinct Direct-PO bucket rather than '
                        'silently dropped.'),
        'icon': 'solar:graph-new-up-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'cost_center', 'item_category', 'period'],
    },
    {
        'slug': 'abc-analysis',
        'group': 'analysis',
        'title': 'Procurement ABC Analysis',
        'subtitle': 'Which items drive purchase spend',
        'description': ('Items ranked by purchase spend with the cumulative Pareto curve and A / B / '
                        'C classes — classified on what was bought, not what was consumed.'),
        'icon': 'solar:ranking-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['vendor', 'project', 'item_category'],
    },
    {
        'slug': 'price-trend',
        'group': 'analysis',
        'title': 'Item Rate & Price Trend',
        'subtitle': 'One item, every price paid for it, over time',
        'description': ('Every committed PO price for a single item over time — min / max / '
                        'weighted-average / latest — against the agreed vendor rate, with deviation '
                        '%, and a side-by-side comparison across vendors.'),
        'icon': 'solar:chart-2-broken',
        'orientation': 'portrait',
        'filters': ['item_required', 'vendor', 'item_category'] + PERIOD,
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
