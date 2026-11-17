"""
The sales report catalogue — one declaration per report.

The frontend hub renders the category nav, the report cards and each report's filter panel from
this registry, so adding a report is a backend-only change plus its report folder. Mirrors
``procurement.reports.catalogue.registry``.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is implicit on every
report and always required.
"""

GROUPS = [
    {'key': 'pipeline', 'label': 'Quotations & Pricing',
     'description': 'What was quoted, what was won, and the prices behind it.',
     'icon': 'solar:tag-price-broken'},
    {'key': 'orders', 'label': 'Orders & Fulfilment',
     'description': 'What customers have ordered, what has left the warehouse, and what is still to bill.',
     'icon': 'solar:delivery-broken'},
    {'key': 'billing', 'label': 'Billing & Tax',
     'description': 'Every sale billed and credited, analysed, and the VAT on it.',
     'icon': 'solar:bill-list-broken'},
    {'key': 'receivables', 'label': 'Receivables & Collections',
     'description': 'Who owes what, for how long, and how well it is being collected.',
     'icon': 'solar:wallet-money-broken'},
    {'key': 'intercompany', 'label': 'Inter-company',
     'description': 'What sister companies owe each other, and what consolidation removes.',
     'icon': 'solar:buildings-2-broken'},
]

# ``source`` names a key in the catalogue/utils payload; ``remote``/``lookupPath`` names an
# action under reports/lookups/.
FILTER_DEFINITIONS = {
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},
    'customer': {'key': 'customer', 'label': 'Customer', 'type': 'select', 'remote': True,
                 'lookupPath': 'customers', 'placeholder': 'All Customers'},
    'salesperson': {'key': 'salesperson', 'label': 'Salesperson', 'type': 'select', 'remote': True,
                    'lookupPath': 'employees', 'placeholder': 'All Salespeople'},
    'project': {'key': 'project', 'label': 'Project', 'type': 'select', 'remote': True,
                'lookupPath': 'projects', 'placeholder': 'All Projects'},
    'warehouse': {'key': 'warehouse', 'label': 'Warehouse', 'type': 'select', 'remote': True,
                  'lookupPath': 'warehouses', 'placeholder': 'All Warehouses'},
    'item': {'key': 'item', 'label': 'Item', 'type': 'select', 'remote': True,
             'lookupPath': 'items-hierarchical', 'placeholder': 'Search Category -> Sub-Category -> Item…'},
    'item_category': {'key': 'item_category', 'label': 'Item Category', 'type': 'select', 'remote': True,
                      'lookupPath': 'item-categories', 'placeholder': 'All Categories'},
    'price_list': {'key': 'price_list', 'label': 'Price List', 'type': 'select', 'remote': True,
                   'lookupPath': 'price-lists', 'placeholder': 'All Price Lists'},
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Customer'},
    'document_kind': {'key': 'document_kind', 'label': 'Document Type', 'type': 'select',
                      'source': 'document_kinds', 'placeholder': 'Invoices and notes'},
    'note_kind': {'key': 'note_kind', 'label': 'Note Type', 'type': 'select',
                  'source': 'note_kinds', 'placeholder': 'Credit and debit notes'},
    'note_status': {'key': 'note_status', 'label': 'Status', 'type': 'select',
                    'source': 'note_statuses', 'placeholder': 'All Statuses'},
    'intercompany_relation': {'key': 'intercompany_relation', 'label': 'Relation', 'type': 'select', 'remote': True,
                              'lookupPath': 'intercompany-relations', 'placeholder': 'The only relation'},
    'delivery_status': {'key': 'delivery_status', 'label': 'Status', 'type': 'select',
                        'source': 'delivery_statuses', 'placeholder': 'All except draft'},
}

PERIOD = ['date_from', 'date_to']

REPORTS = [
    # ── Quotations & Pricing ────────────────────────────────────────────────
    {
        'slug': 'quotation-conversion',
        'group': 'pipeline',
        'title': 'Quotation Conversion',
        'subtitle': 'Quoted ▸ won ▸ lost, and why',
        'description': ('Quotations dated in the period by outcome, win rate by salesperson and customer, '
                        'and the reasons quotations were lost.'),
        'icon': 'solar:chart-2-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer', 'salesperson'],
    },
    {
        'slug': 'price-list-audit',
        'group': 'pipeline',
        'title': 'Price List Audit',
        'subtitle': 'Every version, its approver and what it changed',
        'description': ('Price list versions created in the period with who approved them, and each '
                        'price added, removed or moved against the version before.'),
        'icon': 'solar:history-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['price_list'],
    },

    # ── Orders & Fulfilment ─────────────────────────────────────────────────
    {
        'slug': 'open-orders',
        'group': 'orders',
        'title': 'Open Orders & Backlog',
        'subtitle': 'Ordered, not yet delivered',
        'description': ('Every approved order line with quantity still to deliver, its value and how late '
                        'it is against the requested date, with the backlog by customer.'),
        'icon': 'solar:clipboard-list-broken',
        'orientation': 'landscape',
        'filters': ['customer', 'salesperson', 'warehouse'],
    },
    {
        'slug': 'delivery-register',
        'group': 'orders',
        'title': 'Delivery Register',
        'subtitle': 'Every truck ticket that left',
        'description': ('Deliveries in the period line by line — order, customer, warehouse, vehicle and '
                        'ticket, quantity, cost of goods, and what has been invoiced or returned.'),
        'icon': 'solar:delivery-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer', 'warehouse', 'delivery_status'],
    },
    {
        'slug': 'delivered-not-invoiced',
        'group': 'orders',
        'title': 'Delivered, Not Invoiced',
        'subtitle': 'Goods gone, bill not raised',
        'description': ('Order lines delivered by the as-at date and not billed by then, valued at the '
                        'order price — exactly what the month-end accrual posts.'),
        'icon': 'solar:box-minimalistic-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'customer'],
    },

    # ── Billing & Tax ───────────────────────────────────────────────────────
    {
        'slug': 'sales-register',
        'group': 'billing',
        'title': 'Sales Register',
        'subtitle': 'Every invoice and note posted',
        'description': ('Posted invoices, debit notes and credit notes in the period with net, VAT and '
                        'total in base currency, tied out to the revenue ledger.'),
        'icon': 'solar:document-text-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer', 'salesperson', 'project', 'document_kind'],
    },
    {
        'slug': 'sales-analysis',
        'group': 'billing',
        'title': 'Sales Analysis',
        'subtitle': 'By customer, item, salesperson or region',
        'description': ('Net sales grouped the way you choose — customer, item, item category, '
                        'salesperson, region, project or month — with quantity and share of total.'),
        'icon': 'solar:graph-new-up-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['group_by', 'customer', 'salesperson', 'item_category', 'item'],
    },
    {
        'slug': 'output-vat-register',
        'group': 'billing',
        'title': 'Output VAT Register',
        'subtitle': 'The sales book (Mushak-6.2)',
        'description': ('Every posted sales document with buyer BIN, Mushak-6.3 number, taxable value, '
                        'output VAT and VAT withheld at source, tied out to the output VAT account.'),
        'icon': 'solar:calculator-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer'],
    },
    {
        'slug': 'note-register',
        'group': 'billing',
        'title': 'Credit & Debit Note Register',
        'subtitle': 'Adjustments to what customers were billed',
        'description': ('Credit and debit notes in the period with reason, the invoice they adjust, value, '
                        'and how much is applied or still open.'),
        'icon': 'solar:notes-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer', 'note_kind', 'note_status'],
    },

    # ── Receivables & Collections ──────────────────────────────────────────
    {
        'slug': 'ar-ageing',
        'group': 'receivables',
        'title': 'AR Ageing',
        'subtitle': 'Who owes what, and how overdue',
        'description': ('Open invoices, debit notes and IPCs per customer, bucketed by days past due, '
                        'with unapplied credits and the net receivable.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'customer'],
    },
    {
        'slug': 'customer-statement',
        'group': 'receivables',
        'title': 'Customer Statement of Account',
        'subtitle': 'Brought forward ▸ movements ▸ closing',
        'description': ('Each customer\'s ledger for the period with a running balance, tied out to the '
                        'ageing at the period end.'),
        'icon': 'solar:document-medicine-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['customer'],
    },
    {
        'slug': 'dso',
        'group': 'receivables',
        'title': 'Days Sales Outstanding',
        'subtitle': 'Days of billing still unpaid',
        'description': ('Receivables open at the period end against what was billed in the period, for '
                        'the company and each customer.'),
        'icon': 'solar:calendar-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['customer'],
    },
    {
        'slug': 'collection-efficiency',
        'group': 'receivables',
        'title': 'Collection Effectiveness',
        'subtitle': 'How much of what was due came in',
        'description': ('The collection effectiveness index for the period, how it is built, and what '
                        'settled receivables — receipts, advances, certificates, credit notes, write-offs.'),
        'icon': 'solar:hand-money-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['customer'],
    },
    # ── Inter-company ───────────────────────────────────────────────────────
    {
        'slug': 'intercompany-reconciliation',
        'group': 'intercompany',
        'title': 'Inter-company Reconciliation',
        'subtitle': 'Due-from against due-to, and why they differ',
        'description': ('Each inter-company invoice beside the buyer bill it became, what each side still '
                        'shows open, and the reason for every difference: goods or cash in transit, a bill '
                        'not booked, or a real mismatch.'),
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'intercompany_relation'],
    },
    {
        'slug': 'intercompany-elimination',
        'group': 'intercompany',
        'title': 'Inter-company Elimination',
        'subtitle': 'What consolidation removes for the period',
        'description': ('Inter-company revenue and cost, the balances to offset and the margin still in the '
                        "buyer's stock, with the elimination entries a consolidator would book."),
        'icon': 'solar:layers-minimalistic-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['intercompany_relation'],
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
