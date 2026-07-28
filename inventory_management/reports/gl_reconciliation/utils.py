"""
D3 — Inventory GL Reconciliation (three-way tie-out).

Answers *"does my subledger agree with the general ledger, and if not, why?"*

This report renders the existing reconciliation engine rather than recomputing
anything: :class:`InventoryReconciliationService` already decomposes the variance
document by document, and duplicating that arithmetic here would produce a report
that could disagree with the reconciliation screen it is meant to evidence. The
report is a printable view of the same numbers.

Three figures, two comparisons:

    leg A   Ledger  vs  Balance cache   — is the subledger internally consistent?
    leg B   Ledger  vs  General Ledger  — does inventory agree with the accounts?

GL balances count ``POSTED`` and ``REVERSED`` journal lines only
(``BALANCE_STATUSES``). A reversed entry stays in the ledger offset by its posted
mirror, so both must be counted for reversals to net to zero, while DRAFT and
SUBMITTED entries are not balances yet. Using any other rule makes this report
disagree with the trial balance for the same account and date.

**No-plug policy.** Every explained bucket names the documents behind it. What
cannot be explained is reported as Residual and is never absorbed into an
adjustment to make the statement balance — a non-zero residual means a posting
path is broken, and writing it off hides the defect instead of fixing it. It is
carried onto the face of the report for that reason.

Portrait: this is a narrow statement of a handful of figures, not a wide register.
"""

from datetime import date

from inventory_management.gl_reconciliation.utils.constants import BALANCE_STATUSES
from inventory_management.gl_reconciliation.utils.control_account_registry import (
    ControlAccountRegistry,
)
from inventory_management.gl_reconciliation.utils.inventory_reconciliation_service import (
    InventoryReconciliationService,
)
from inventory_management.gl_reconciliation.utils.subledger_valuation_service import (
    SubledgerValuationService,
)

from ..base import (
    FMT_INT, FMT_MONEY, BaseInventoryReport, ZERO,
    breakdown_section, card, cards_section, chart, column,
    fmt_date, fmt_int, fmt_number, info_section, note_section,
    table_section, to_decimal,
)

RECONCILED = 'Reconciled'
NOT_RECONCILED = 'Not reconciled — investigate'

#: A bucket smaller than this in absolute terms is not worth a detail line.
LINE_LIMIT = 200

BUCKET_COLUMNS = [
    column('label', 'Variance Explanation', width=3.0, excel_width=44),
    column('count', 'Documents', FMT_INT, width=0.9),
    column('amount', 'Amount', FMT_MONEY, width=1.4),
    column('kind', 'Type', width=1.2, align='center', excel_width=18),
]

ACCOUNT_COLUMNS = [
    column('account_code', 'Account Code', width=1.1, excel_width=18),
    column('account_name', 'Inventory Control Account', width=2.6, excel_width=40),
    column('debit', 'Debit', FMT_MONEY, width=1.2),
    column('credit', 'Credit', FMT_MONEY, width=1.2),
    column('value', 'GL Balance', FMT_MONEY, width=1.3, formula='={debit}-{credit}'),
]

DETAIL_COLUMNS = [
    column('bucket_label', 'Variance Explanation', width=2.4, excel_width=38),
    column('reference', 'Document', width=1.8, excel_width=28),
    column('description', 'Detail', width=2.6, excel_width=44),
    column('amount', 'Amount', FMT_MONEY, width=1.3),
]


class GLReconciliationReport(BaseInventoryReport):

    REPORT_NAME = 'Inventory GL Reconciliation'
    IS_LANDSCAPE = False          # portrait: a statement, not a register
    SHEET_TITLE = 'GL Reconciliation'

    def build(self, params):
        company = self.ctx.resolve_company(params)
        warehouse = self.ctx.resolve_warehouse(params, company)
        as_of = self.ctx.as_of(params)

        # The engine treats as_of=None as "today", which is the only case where
        # the live balance cache is comparable; pass None rather than today's
        # date so leg A is evaluated instead of silently skipped.
        effective_as_of = None if as_of >= date.today() else as_of

        result = InventoryReconciliationService().preview(
            company.id, as_of=effective_as_of,
            warehouse_id=warehouse.id if warehouse else None, detailed=True)
        figures, buckets = result['figures'], result['buckets']

        valuation = SubledgerValuationService()
        account_ids = ControlAccountRegistry().account_ids(company.id)
        accounts = [
            {'account_code': row.get('account_code') or '—',
             'account_name': row.get('account_name') or '—',
             'debit': to_decimal(row.get('debit')),
             'credit': to_decimal(row.get('credit')),
             'value': to_decimal(row.get('value'))}
            for row in valuation.gl_value_by_account(
                company.id, effective_as_of, account_ids)
        ]

        ledger_value = to_decimal(figures.get('ledger_value'))
        gl_value = to_decimal(figures.get('gl_value'))
        balance_value = figures.get('balance_value')
        gross_variance = to_decimal(figures.get('gross_variance'))
        residual = to_decimal(figures.get('residual_variance'))
        explained = to_decimal(figures.get('explained_total'))
        drift = figures.get('subledger_drift')
        reconciled = bool(figures.get('is_reconciled'))

        bucket_rows = [
            {'bucket': bucket.get('bucket'),
             'label': bucket.get('label') or str(bucket.get('bucket')),
             'count': bucket.get('count') or 0,
             'amount': to_decimal(bucket.get('amount')),
             'abs_amount': abs(to_decimal(bucket.get('amount'))),
             'kind': ('Residual' if bucket.get('is_residual')
                      else 'Diagnostic' if bucket.get('is_diagnostic') else 'Explained'),
             'note': bucket.get('note') or ''}
            for bucket in buckets
        ]
        explained_rows = [row for row in bucket_rows if row['kind'] == 'Explained']
        diagnostic_rows = [row for row in bucket_rows if row['kind'] == 'Diagnostic']

        detail_rows = []
        for bucket in buckets:
            for line in (bucket.get('lines') or [])[:LINE_LIMIT]:
                detail_rows.append({
                    'bucket_label': bucket.get('label') or str(bucket.get('bucket')),
                    'reference': (line.get('reference') or line.get('document_no')
                                  or line.get('doc_no') or '—'),
                    'description': line.get('description') or line.get('note') or '—',
                    'amount': to_decimal(line.get('amount')),
                })

        top = figures.get('top_bucket') or {}

        info = {
            'company': company.company_name,
            'as_at': fmt_date(as_of),
            'warehouse': warehouse.name if warehouse else 'All Warehouses',
            'gl_balance_rule': f'Journal lines in {" / ".join(BALANCE_STATUSES)} only',
            'control_accounts': fmt_int(figures.get('control_account_count') or 0),
            'reconciliation_status': RECONCILED if reconciled else NOT_RECONCILED,
            'balance_cache_value': (fmt_number(to_decimal(balance_value))
                                    if balance_value is not None
                                    else 'Not comparable at a historical cut-off'),
            'largest_single_cause': (f"{top.get('label')} ({fmt_number(to_decimal(top.get('amount')))})"
                                     if top else '— (nothing material)'),
            'subledger_drift_ledger_vs_balance': (
                fmt_number(to_decimal(drift)) if drift is not None
                else 'Not evaluated for a historical cut-off'),
        }

        sections = [
            cards_section([
                card('Subledger (Ledger)', fmt_number(ledger_value), color='primary'),
                card('General Ledger', fmt_number(gl_value), color='info'),
                card('Gross Variance', fmt_number(gross_variance),
                     color='success' if gross_variance == ZERO else 'warning'),
                card('Unexplained Residual', fmt_number(residual),
                     color='success' if residual == ZERO else 'danger'),
            ], header='Three-way Tie-out'),
            info_section(info),
            breakdown_section(
                header='Inventory Control Accounts (General Ledger side)',
                rows=accounts,
                columns=ACCOUNT_COLUMNS,
                chart=chart('bar', 'account_name', 'value', title='GL Balance by Account'),
                share_column='value',
                totals={'debit': 'sum', 'credit': 'sum', 'value': 'sum'},
                empty_text='No inventory control accounts are configured for this company.',
            ),
            breakdown_section(
                header='What Explains the Variance',
                rows=explained_rows,
                columns=BUCKET_COLUMNS,
                chart=chart('bar', 'label', 'abs_amount', title='Variance by Cause'),
                totals={'amount': 'sum'},
                empty_text='The subledger agrees with the general ledger — nothing to explain.',
            ),
            breakdown_section(
                header='Diagnostics (context, not part of the variance)',
                rows=diagnostic_rows,
                columns=BUCKET_COLUMNS,
                empty_text='No diagnostic findings.',
            ),
            table_section(
                header='Documents Behind the Variance',
                columns=DETAIL_COLUMNS,
                rows=detail_rows,
                totals={'amount': 'sum'},
                empty_text='No individual documents are implicated in the variance.',
            ),
            note_section(
                'The tie-out compares three figures. The stock ledger is the append-only truth; '
                'the balance cache is what the position reports read; the general ledger is what '
                'the financial statements read. Ledger against balance (leg A) asks whether the '
                'subledger is internally consistent; ledger against GL (leg B) asks whether '
                'inventory agrees with the accounts. GL balances count '
                f'{" and ".join(BALANCE_STATUSES)} journal lines only — a reversed entry remains '
                'in the ledger offset by its posted mirror, so both must be counted for reversals '
                'to net to zero, while draft and submitted entries are not balances yet. Any other '
                'rule makes this figure disagree with the trial balance for the same account and '
                'date. Explained buckets are mutually exclusive: each one claims the documents it '
                'accounts for, so the explained amounts and the residual add back to the gross '
                'variance by construction.',
                header='What is being compared, and on what basis',
            ),
            note_section(
                'No-plug policy. Whatever the buckets cannot account for is reported as Residual '
                'and is never written off to make the statement balance. A non-zero residual means '
                'a posting path is broken — a document that moved stock without a voucher, or a '
                'voucher that hit a control account without stock — and the fix is to repair that '
                'path, not to post an adjustment that conceals it. Explained variances should be '
                'cleared by actioning the documents listed above; only genuine, evidenced '
                'differences may be routed to an adjustment, and each one keeps its link back to '
                f'the document that caused it. Residual at this cut-off: {fmt_number(residual)}. '
                f'Explained: {fmt_number(explained)}. Gross variance: {fmt_number(gross_variance)}.',
                header='No-plug policy',
            ),
        ]

        sub_title = f'Three-way tie-out as at {fmt_date(as_of)}'
        if warehouse:
            sub_title = f'{warehouse.name} — {sub_title}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
