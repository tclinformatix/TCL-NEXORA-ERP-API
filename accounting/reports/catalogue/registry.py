"""
The accounting report catalogue — one declaration per report.

The frontend hub is driven entirely by this registry: it renders the category nav, the report
cards and each report's filter panel from what it finds here, so adding a report is a
backend-only change plus its report folder. Mirrors
``procurement.reports.catalogue.registry`` / ``inventory_management.reports.catalogue.registry``.

``filters`` names entries in :data:`FILTER_DEFINITIONS`; ``company_id`` is implicit on every
report and always required.

Groups are declared here in full even before their reports exist — the hub hides an empty group,
and keeping the shape visible is what stops the catalogue drifting into an arbitrary pile as it
fills up.
"""

GROUPS = [
    {'key': 'statements', 'label': 'Financial Statements',
     'description': 'The statutory set — what the business owns, owes, earned and spent.',
     'icon': 'solar:document-text-broken'},
    {'key': 'ledger', 'label': 'General Ledger & Vouchers',
     'description': 'Every posting, every voucher, and everything still waiting to be posted.',
     'icon': 'solar:notebook-broken'},
    {'key': 'subledger', 'label': 'Receivables, Payables & Parties',
     'description': 'Who owes you, who you owe, how old it is, and whether the sub-ledger ties '
                    'back to its control account.',
     'icon': 'solar:users-group-rounded-broken'},
    {'key': 'treasury', 'label': 'Bank, Cash & Treasury',
     'description': 'Where the money physically is, what has cleared, and what is still in '
                    'flight.',
     'icon': 'solar:card-transfer-broken'},
    {'key': 'tax', 'label': 'Tax & Statutory',
     'description': 'Input VAT, withholding tax deducted, and what each tax code has collected.',
     'icon': 'solar:bill-list-broken'},
    {'key': 'assets', 'label': 'Fixed Assets',
     'description': 'Cost, depreciation and disposals as the general ledger sees them.',
     'icon': 'solar:buildings-broken'},
    {'key': 'analysis', 'label': 'Management & Analysis',
     'description': 'Cost centre, project and budget performance, and where the spend goes.',
     'icon': 'solar:chart-square-broken'},
    {'key': 'audit', 'label': 'Masters & Audit',
     'description': 'The chart itself, who did what, and everything that must be clean before '
                    'a period closes.',
     'icon': 'solar:shield-check-broken'},
]

# Reusable filter descriptors. ``source`` names a key in the catalogue/utils payload;
# ``remote``/``lookupPath`` names an action under reports/lookups/.
FILTER_DEFINITIONS = {
    # ── period ───────────────────────────────────────────────────────────────
    'fiscal_year': {'key': 'fiscal_year', 'label': 'Fiscal Year', 'type': 'select',
                    'source': 'fiscal_years', 'placeholder': 'Current fiscal year'},
    'fiscal_period': {'key': 'fiscal_period', 'label': 'Fiscal Period', 'type': 'select',
                      'remote': True, 'lookupPath': 'fiscal-periods',
                      'placeholder': 'Whole year', 'dependsOn': 'fiscal_year',
                      'dependsOnParam': 'fiscal_year'},
    'date_from': {'key': 'date_from', 'label': 'From Date', 'type': 'date'},
    'date_to': {'key': 'date_to', 'label': 'To Date', 'type': 'date'},
    'as_of_date': {'key': 'as_of_date', 'label': 'As At Date', 'type': 'date'},

    # ── chart of accounts ────────────────────────────────────────────────────
    # `default` is deliberately non-empty. The account pickers below declare `dependsOn:
    # 'coa_entity'`, and the filter panel locks a dependent select while its parent has no
    # value — mother COA is a legitimate choice whose stored value would otherwise be blank,
    # which would leave the account picker disabled forever. 'mother' is the token
    # `AccountingReportContext.resolve_coa_scope` decodes back to the mother chart.
    'coa_entity': {'key': 'coa_entity', 'label': 'Chart of Accounts', 'type': 'select',
                   'source': 'coa_scopes', 'placeholder': 'Mother COA', 'default': 'mother'},
    # Scoped to the selected chart of accounts: without this the picker would offer accounts
    # from a chart the report is not reading, and every pick would 400.
    'account': {'key': 'account', 'label': 'Account', 'type': 'select',
                'remote': True, 'lookupPath': 'accounts', 'placeholder': 'All Accounts',
                'dependsOn': 'coa_entity', 'dependsOnParam': 'coa_entity'},
    'account_required': {'key': 'account', 'label': 'Account', 'type': 'select',
                         'remote': True, 'lookupPath': 'accounts',
                         'placeholder': 'Search code or name…', 'required': True,
                         'dependsOn': 'coa_entity', 'dependsOnParam': 'coa_entity'},
    'account_type': {'key': 'account_type', 'label': 'Account Type', 'type': 'select',
                     'source': 'account_types', 'placeholder': 'All Types'},

    # ── dimensions ───────────────────────────────────────────────────────────
    'project': {'key': 'project', 'label': 'Project', 'type': 'select',
                'remote': True, 'lookupPath': 'projects', 'placeholder': 'All Projects'},
    'cost_center': {'key': 'cost_center', 'label': 'Cost Center', 'type': 'select',
                    'remote': True, 'lookupPath': 'cost-centers',
                    'placeholder': 'All Cost Centers'},
    'subsidiary_entity': {'key': 'subsidiary_entity', 'label': 'Party', 'type': 'select',
                          'remote': True, 'lookupPath': 'parties', 'placeholder': 'All Parties'},
    'party_required': {'key': 'subsidiary_entity', 'label': 'Party', 'type': 'select',
                       'remote': True, 'lookupPath': 'parties',
                       'placeholder': 'Search supplier, customer, employee…', 'required': True},
    'entity_type': {'key': 'entity_type', 'label': 'Party Type', 'type': 'select',
                    'source': 'entity_types', 'placeholder': 'All Party Types'},
    'journal': {'key': 'journal', 'label': 'Voucher Type', 'type': 'select',
                'remote': True, 'lookupPath': 'journals', 'placeholder': 'All Voucher Types'},
    'bank_account': {'key': 'bank_account', 'label': 'Bank Account', 'type': 'select',
                     'remote': True, 'lookupPath': 'bank-accounts',
                     'placeholder': 'All Bank Accounts'},
    'bank_account_required': {'key': 'bank_account', 'label': 'Bank Account', 'type': 'select',
                              'remote': True, 'lookupPath': 'bank-accounts',
                              'placeholder': 'Choose an account…', 'required': True},

    # ── presentation ─────────────────────────────────────────────────────────
    'depth': {'key': 'depth', 'label': 'Detail Level', 'type': 'select',
              'source': 'depths', 'placeholder': 'Standard (2 levels)'},
    'comparative': {'key': 'comparative', 'label': 'Compare With', 'type': 'select',
                    'source': 'comparatives', 'placeholder': 'No comparison'},
    'group_by': {'key': 'group_by', 'label': 'Group By', 'type': 'select',
                 'source': 'group_by_options', 'placeholder': 'Voucher Type'},
    'period_grain': {'key': 'period_grain', 'label': 'Columns', 'type': 'select',
                     'source': 'period_grains', 'placeholder': 'Month'},
    'include_zero': {'key': 'include_zero', 'label': 'Include zero-balance accounts',
                     'type': 'boolean', 'default': False},
    'include_unposted': {'key': 'include_unposted',
                         'label': 'Include unposted vouchers (provisional)',
                         'type': 'boolean', 'default': False},
    'companies': {'key': 'companies', 'label': 'Consolidate With', 'type': 'multiselect',
                  'source': 'consolidation_companies', 'placeholder': 'This company only'},
    'status': {'key': 'status', 'label': 'Voucher Status', 'type': 'select',
               'source': 'voucher_statuses', 'placeholder': 'All Statuses'},
    'search': {'key': 'search', 'label': 'Search', 'type': 'text',
               'placeholder': 'Voucher no / reference / narration'},
}

#: The period block every movement-style report opens with.
PERIOD = ['fiscal_year', 'fiscal_period', 'date_from', 'date_to']
#: The dimensions that narrow any ledger-derived figure.
DIMENSIONS = ['cost_center', 'project', 'subsidiary_entity', 'journal']

REPORTS = [
    # ── Group 1 — Financial Statements ──────────────────────────────────────
    {
        'slug': 'trial-balance',
        'group': 'statements',
        'title': 'Trial Balance',
        'subtitle': 'Opening ▸ Debit ▸ Credit ▸ Closing, and it must balance',
        'description': ('Every account with its opening balance, movement in the period and '
                        'closing balance, grouped by account type at whatever level of the chart '
                        'you ask for. The grand total proves total debits equal total credits — '
                        'if it does not, the ledger has a problem this report will show you.'),
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'account_type', 'depth'] + DIMENSIONS
                   + ['include_zero', 'include_unposted', 'companies'],
    },
    {
        'slug': 'balance-sheet',
        'group': 'statements',
        'title': 'Balance Sheet',
        'subtitle': 'Statement of Financial Position, as at a date',
        'description': ('Assets against liabilities and equity at a chosen date, laid out down '
                        'the chart of accounts. Because the system runs no year-end closing '
                        'entry, retained earnings brought forward and profit for the period are '
                        'derived by the report so the statement balances.'),
        'icon': 'solar:documents-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['as_of_date', 'coa_entity', 'depth', 'comparative',
                             'cost_center', 'project', 'include_zero', 'include_unposted',
                             'companies'],
    },
    {
        'slug': 'income-statement',
        'group': 'statements',
        'title': 'Income Statement',
        'subtitle': 'Profit & Loss for a period',
        'description': ('Revenue less expenditure for the period, down the chart of accounts, '
                        'with each line as a percentage of revenue and an optional comparison '
                        'against the prior period or prior year.'),
        'icon': 'solar:chart-2-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['coa_entity', 'depth', 'comparative'] + DIMENSIONS
                   + ['include_zero', 'include_unposted', 'companies'],
    },
    {
        'slug': 'cash-flow-statement',
        'group': 'statements',
        'title': 'Cash Flow Statement',
        'subtitle': 'Indirect method — operating, investing, financing',
        'description': ('Profit reconciled to the actual movement in cash and bank: non-cash '
                        'charges added back, working-capital movements applied, then investing '
                        'and financing flows. Reconciles to the opening and closing balance of '
                        'every cash and bank account.'),
        'icon': 'solar:water-drop-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['coa_entity', 'comparative', 'include_unposted'],
    },
    {
        'slug': 'equity-changes',
        'group': 'statements',
        'title': 'Statement of Changes in Equity',
        'subtitle': 'How equity moved over the period',
        'description': ('Opening equity, every movement on each equity account, the profit or '
                        'loss recognised for the period, and closing equity — the bridge between '
                        'two balance sheets.'),
        'icon': 'solar:transfer-horizontal-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['coa_entity', 'depth', 'include_unposted'],
    },
    {
        'slug': 'pl-comparative',
        'group': 'statements',
        'title': 'Comparative Profit & Loss',
        'subtitle': 'Month by month across the year',
        'description': ('The income statement spread across the year as one column per month or '
                        'quarter, with a total column and a trend chart — where a cost started '
                        'climbing, seen at a glance rather than by running twelve reports.'),
        'icon': 'solar:graph-new-broken',
        'orientation': 'landscape',
        'filters': ['fiscal_year', 'coa_entity', 'period_grain', 'depth'] + DIMENSIONS
                   + ['include_zero', 'include_unposted'],
    },
    {
        'slug': 'financial-ratios',
        'group': 'statements',
        'title': 'Financial Ratios & Key Indicators',
        'subtitle': 'Liquidity, leverage, profitability, efficiency',
        'description': ('The standard ratio set computed from the same balance sheet and income '
                        'statement builders the statements themselves use, each shown with the '
                        'figures behind it so a number can always be traced.'),
        'icon': 'solar:pulse-broken',
        # Landscape: every ratio prints its numerator and denominator beside it, which is eight
        # columns. Must match FinancialRatiosReport.IS_LANDSCAPE — the catalogue test asserts it.
        'orientation': 'landscape',
        'filters': PERIOD + ['as_of_date', 'coa_entity', 'comparative', 'include_unposted'],
    },

    # ── Group 2 — General Ledger & Vouchers ─────────────────────────────────
    {
        'slug': 'general-ledger',
        'group': 'ledger',
        'title': 'General Ledger',
        'subtitle': 'Every posting to an account, with a running balance',
        'description': ('Account by account: opening balance, every journal line in the period '
                        'with its voucher, narration, cost centre and party, a running balance '
                        'down the page, and the closing balance. Leave the account filter empty '
                        'to print the whole ledger.'),
        'icon': 'solar:notebook-bookmark-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'account', 'account_type'] + DIMENSIONS
                   + ['include_unposted', 'search'],
    },
    {
        'slug': 'voucher-register',
        'group': 'ledger',
        'title': 'Voucher Register (Day Book)',
        'subtitle': 'Every voucher raised, grouped and totalled',
        'description': ('The day book: each voucher in the period with its type, date, reference, '
                        'narration and total debit and credit, grouped by voucher type or by '
                        'date. The place to answer "what did we post last Tuesday".'),
        'icon': 'solar:calendar-mark-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'journal', 'status', 'group_by',
                             'include_unposted', 'search'],
    },
    {
        'slug': 'journal-line-register',
        'group': 'ledger',
        'title': 'Journal Line Register',
        'subtitle': 'One row per line — the Excel workhorse',
        'description': ('Every journal line, flat, carrying every dimension it has: date, '
                        'voucher, type, account, cost centre, project, party, debit, credit and '
                        'narration. Built to be pivoted in Excel rather than read on screen.'),
        'icon': 'solar:list-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'account', 'account_type'] + DIMENSIONS
                   + ['include_unposted', 'search'],
    },
    {
        'slug': 'voucher-pipeline',
        'group': 'ledger',
        'title': 'Draft & Pending Voucher Register',
        'subtitle': 'What is not posted yet, and who is sitting on it',
        'description': ('Every voucher still in draft, submitted or resubmitted — its age, the '
                        'approval layer it is waiting on and the approver it is with — plus '
                        'submission-to-approval turnaround. Unposted vouchers are the usual '
                        'reason a period cannot close.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'journal', 'status', 'search'],
    },
    {
        'slug': 'voucher-reversal',
        'group': 'ledger',
        'title': 'Reversed & Archived Vouchers',
        'subtitle': 'What was undone, and what it was undone by',
        'description': ('Every reversed voucher paired with the mirror voucher that reversed it, '
                        'plus archived vouchers — with the value involved and who did it. A '
                        'control report: a rising reversal count is a process problem.'),
        'icon': 'solar:undo-left-round-broken',
        'orientation': 'landscape',
        'filters': PERIOD + ['coa_entity', 'journal', 'search'],
    },
    # ── Group 3 — Receivables, Payables & Parties ───────────────────────────
    {
        'slug': 'ap-aging',
        'group': 'subledger',
        'title': 'Accounts Payable Ageing',
        'subtitle': 'What is owed to each supplier, and how old it is',
        'description': ('Every supplier with an outstanding balance, bucketed not yet due / 1-30 '
                        '/ 31-60 / 61-90 / 90+ days. Invoiced payables (a posted vendor bill) are '
                        'shown separately from goods received but not yet invoiced, because only '
                        'one of them has a supplier invoice behind it.'),
        'icon': 'solar:hourglass-broken',
        'orientation': 'landscape',
        'filters': ['as_of_date', 'subsidiary_entity'],
    },
    {
        'slug': 'gr-ir',
        'group': 'subledger',
        'title': 'GR-IR Reconciliation',
        'subtitle': 'Received, not yet invoiced',
        'description': ('Per supplier and purchase order, the value received against the value '
                        'billed and the balance still sitting in the GR-IR clearing account. '
                        'Compare its total against that account in the Trial Balance — a '
                        'difference means something bypassed the receipt-to-bill flow.'),
        'icon': 'solar:scale-broken',
        'orientation': 'landscape',
        'filters': ['subsidiary_entity'],
    },

    # ── Group 5 — Tax & Statutory ────────────────────────────────────────────
    {
        'slug': 'vat-register',
        'group': 'tax',
        'title': 'Input VAT Register',
        'subtitle': 'VAT charged on supplier bills',
        'description': ('Input VAT on posted vendor bills, by supplier and by supplier invoice '
                        'date, with the bill count behind each figure. Draft and pending bills '
                        'are excluded — their VAT is not yet recoverable.'),
        'icon': 'solar:bill-check-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['subsidiary_entity'],
    },
    {
        'slug': 'ait-register',
        'group': 'tax',
        'title': 'Withholding Tax (AIT) Register',
        'subtitle': 'Advance income tax deducted at billing',
        'description': ('AIT withheld on posted vendor bills, by supplier and by supplier invoice '
                        'date. Tax withheld at payment time is recorded on the payment document '
                        'and appears in the Payment Register instead, so this is the bill-side '
                        'register rather than the whole of the company withholding.'),
        'icon': 'solar:bill-list-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['subsidiary_entity'],
    },

    {
        'slug': 'voucher-sequence-audit',
        'group': 'ledger',
        'title': 'Voucher Numbering Audit',
        'subtitle': 'Gaps and duplicates in the document number run',
        'description': ('Each voucher type\'s document number sequence checked end to end for '
                        'missing numbers and duplicates. A gap is not proof of anything on its '
                        'own, but an unexplained one is what an auditor asks about first.'),
        'icon': 'solar:hashtag-square-broken',
        'orientation': 'portrait',
        'filters': PERIOD + ['coa_entity', 'journal'],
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
