"""
Voucher Register (Day Book) — every voucher raised in the period, one row each.

Where the Journal Line Register is a line-level export, this is the document-level view: one row
per voucher with its total debit and credit, grouped by voucher type or by date. The report that
answers "what did we post last Tuesday", and the one an auditor asks for first.

A voucher's total is the sum of its debit column, which equals the sum of its credit column for
any voucher the posting engine accepted. Both are printed, because the pair not matching on a
row is exactly the anomaly worth seeing — the Period Close Health report exists to chase it, but
this is where it usually shows up first.
"""

from django.db.models import Count, DecimalField, Q, Sum
from django.db.models.functions import Coalesce

from ..base import (
    BASE_CURRENCY_NOTE, FMT_DATE, FMT_INT, FMT_MONEY, PROVISIONAL_NOTE, ZERO,
    BaseAccountingReport, GLQuery,
    card, cards_section, chart, breakdown_section, column, countif, fmt_date, fmt_int,
    fmt_number, group_row, info_section, note_section, subtotal_row, sumif, table_section,
)

DETAIL_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('doc_no', 'Voucher No', width=1.2, excel_width=20),
    column('journal', 'Voucher Type', width=1.2, excel_width=20),
    column('status', 'Status', width=0.85, align='center', excel_width=14),
    column('reference', 'Reference', width=1.2, excel_width=22),
    column('narration', 'Narration', width=2.6, excel_width=46),
    column('source', 'Source', width=0.9, align='center', excel_width=14),
    column('lines', 'Lines', FMT_INT, width=0.6),
    column('debit', 'Debit', FMT_MONEY, width=1.1),
    column('credit', 'Credit', FMT_MONEY, width=1.1),
]

BREAKDOWN_COLUMNS = [
    column('journal', 'Voucher Type', width=1.8, excel_width=26),
    column('vouchers', 'Vouchers', FMT_INT, width=0.8,
           excel_agg=countif('journal', 'journal')),
    column('debit', 'Value', FMT_MONEY, width=1.3,
           excel_agg=sumif('journal', 'journal', 'debit')),
]

GROUP_BY_LABELS = {'journal': 'Voucher Type', 'date': 'Date', 'none': 'No grouping'}

MANUAL_SOURCE = 'Manual'


class VoucherRegisterReport(BaseAccountingReport):

    REPORT_NAME = 'Voucher Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Voucher Register'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        include_unposted = ctx.include_unposted(params)
        journal = ctx.resolve_journal(params, company)
        status = (params.get('status') or '').strip().upper()
        search = (params.get('search') or '').strip()
        group_by = (params.get('group_by') or 'journal').strip().lower()
        if group_by not in GROUP_BY_LABELS:
            group_by = 'journal'

        gl = GLQuery(company, scope, journal=journal, include_unposted=include_unposted)
        queryset = gl.entries(date_from, date_to)
        if status:
            queryset = queryset.filter(status=status)
        if search:
            queryset = queryset.filter(
                Q(doc_no__icontains=search) | Q(reference__icontains=search)
                | Q(narration__icontains=search))

        money = DecimalField(max_digits=30, decimal_places=6)
        queryset = queryset.annotate(
            line_count=Count('lines', distinct=True),
            debit_total=Coalesce(Sum('lines__debit'), ZERO, output_field=money),
            credit_total=Coalesce(Sum('lines__credit'), ZERO, output_field=money),
        )

        entries = list(queryset.order_by(*_ordering(group_by)))
        rows, totals, by_journal = self._rows(entries, group_by)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'status': status or 'All Statuses',
            'grouped_by': GROUP_BY_LABELS[group_by],
            'search': search or '—',
            'basis': ('Posted + unposted (PROVISIONAL)' if include_unposted
                      else 'Posted and reversed vouchers only'),
        }

        sections = [
            cards_section([
                card('Vouchers', fmt_int(len(entries)), color='primary', fmt='int'),
                card('Journal Lines', fmt_int(totals['lines']), color='info', fmt='int'),
                card('Total Debit', fmt_number(totals['debit']), color='success',
                     excel_sum='debit'),
                card('Total Credit', fmt_number(totals['credit']), color='warning',
                     excel_sum='credit'),
                card('System Generated', fmt_int(totals['system']), color='muted', fmt='int'),
                card('Unbalanced Vouchers', fmt_int(totals['unbalanced']),
                     color='success' if not totals['unbalanced'] else 'danger', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Voucher Type',
                rows=by_journal,
                columns=BREAKDOWN_COLUMNS,
                chart=chart('donut', 'journal', 'debit', title='Posted value by voucher type'),
                share_column='debit',
                totals={'vouchers': 'sum', 'debit': 'sum'},
            ),
            table_section(
                header='Voucher Register',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'lines': 'sum', 'debit': 'sum', 'credit': 'sum'},
                grouped=group_by != 'none',
                empty_text='No voucher matches the selected filters.',
            ),
            note_section(_unbalanced_note(totals['unbalanced']), header='Balancing'),
            note_section(BASE_CURRENCY_NOTE),
        ]
        if include_unposted:
            sections.insert(0, note_section(PROVISIONAL_NOTE, header='Provisional'))

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _rows(entries, group_by):
        rows, by_journal = [], {}
        totals = {'lines': 0, 'debit': ZERO, 'credit': ZERO, 'system': 0, 'unbalanced': 0}

        current_key, band = None, None

        def close_band():
            if band is not None:
                rows.append(subtotal_row(f'Total — {band["label"]}',
                                         {'lines': band['lines'], 'debit': band['debit'],
                                          'credit': band['credit']}, level=0))

        for entry in entries:
            key, label = _band_of(entry, group_by)
            if group_by != 'none' and key != current_key:
                close_band()
                rows.append(group_row(label, level=0))
                current_key, band = key, {'label': label, 'lines': 0,
                                          'debit': ZERO, 'credit': ZERO}

            debit = entry.debit_total or ZERO
            credit = entry.credit_total or ZERO
            journal_name = getattr(entry.journal, 'name', '') or ''

            rows.append({
                'date': entry.date,
                'doc_no': entry.doc_no or '',
                'journal': journal_name,
                'status': entry.status,
                'reference': entry.reference or '',
                'narration': entry.narration or '',
                'source': entry.system_source or (MANUAL_SOURCE if not entry.is_system_generated
                                                  else 'System'),
                'lines': entry.line_count,
                'debit': debit,
                'credit': credit,
            })

            totals['lines'] += entry.line_count
            totals['debit'] += debit
            totals['credit'] += credit
            if entry.is_system_generated:
                totals['system'] += 1
            if debit != credit:
                totals['unbalanced'] += 1
            if band is not None:
                band['lines'] += entry.line_count
                band['debit'] += debit
                band['credit'] += credit

            bucket = by_journal.setdefault(journal_name, {'journal': journal_name,
                                                          'vouchers': 0, 'debit': ZERO})
            bucket['vouchers'] += 1
            bucket['debit'] += debit

        if group_by != 'none':
            close_band()
        return rows, totals, sorted(by_journal.values(), key=lambda entry: -entry['debit'])


def _ordering(group_by):
    if group_by == 'journal':
        return ('journal__name', 'date', 'doc_no')
    return ('date', 'doc_no')


def _band_of(entry, group_by):
    if group_by == 'journal':
        name = getattr(entry.journal, 'name', '') or 'Unassigned'
        return entry.journal_id, name
    if group_by == 'date':
        return entry.date, fmt_date(entry.date)
    return None, ''


def _unbalanced_note(count):
    if not count:
        return 'Every voucher listed has equal debits and credits.'
    return (f'{count} voucher(s) listed do not have equal debits and credits. A voucher can only '
            f'reach POSTED through the posting engine, which rejects an unbalanced entry, so an '
            f'unbalanced posted voucher indicates data written around the engine. Investigate '
            f'these before closing the period.')
