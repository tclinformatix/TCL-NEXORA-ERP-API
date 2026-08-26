"""
Reversed & Archived Vouchers — what was undone, and what undid it.

A reversal is two documents: the original, flipped to REVERSED, and a mirror voucher posted with
its debits and credits swapped (``JournalEntry.reversal_of`` points from the mirror back to the
original). Both stay in the ledger and both count towards balances — that is exactly why
:data:`~accounting.constants.BALANCE_STATUSES` includes REVERSED.

This report pairs them up so each reversal reads as one line rather than two unexplained ones,
and lists archived vouchers alongside. It is a control report: reversals are legitimate, but a
rising count, or a cluster against one voucher type or one month, is a process problem worth
finding before an auditor does.
"""

from django.db.models import DecimalField, Q, Sum
from django.db.models.functions import Coalesce

from accounting.models import JournalEntry

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, ZERO,
    BaseAccountingReport, card, cards_section, chart, breakdown_section, column, fmt_date,
    fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.domain import coa_scope_q

DETAIL_COLUMNS = [
    column('date', 'Original Date', FMT_DATE, width=0.95, excel_width=14),
    column('doc_no', 'Original Voucher', width=1.2, excel_width=20),
    column('journal', 'Voucher Type', width=1.1, excel_width=18),
    column('outcome', 'Outcome', width=0.9, align='center', excel_width=14),
    column('narration', 'Narration', width=2.4, excel_width=42),
    column('reversal_doc_no', 'Reversed By', width=1.2, excel_width=20),
    column('reversal_date', 'Reversal Date', FMT_DATE, width=0.95, excel_width=14),
    column('lag_days', 'Lag (days)', FMT_INT, width=0.7),
    column('value', 'Value', FMT_MONEY, width=1.1),
]

BREAKDOWN_COLUMNS = [
    column('journal', 'Voucher Type', width=1.8, excel_width=26),
    column('count', 'Vouchers', FMT_INT, width=0.8),
    column('value', 'Value', FMT_MONEY, width=1.3),
]

REVERSED = 'Reversed'
ARCHIVED = 'Archived'
UNPAIRED = '(no mirror found)'


class VoucherReversalReport(BaseAccountingReport):

    REPORT_NAME = 'Reversed & Archived Vouchers'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Reversals'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        journal = ctx.resolve_journal(params, company)
        search = (params.get('search') or '').strip()

        money = DecimalField(max_digits=30, decimal_places=6)
        base = (JournalEntry.objects.filter(company=company, status__in=(REVERSED.upper(),
                                                                        ARCHIVED.upper()))
                .filter(coa_scope_q(scope))
                .filter(date__gte=date_from, date__lte=date_to)
                .select_related('journal'))
        if journal:
            base = base.filter(journal=journal)
        if search:
            base = base.filter(
                Q(doc_no__icontains=search) | Q(reference__icontains=search)
                | Q(narration__icontains=search))
        base = base.annotate(
            value_total=Coalesce(Sum('lines__debit'), ZERO, output_field=money),
        ).order_by('date', 'doc_no')

        originals = list(base)
        mirrors = _mirrors_for(originals)
        rows, totals, by_journal = self._rows(originals, mirrors)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Reversed Vouchers', fmt_int(totals['reversed']), color='warning', fmt='int'),
                card('Archived Vouchers', fmt_int(totals['archived']), color='muted', fmt='int'),
                card('Total Value', fmt_number(totals['value']), color='danger',
                     excel_sum='value'),
                card('Unpaired Reversals', fmt_int(totals['unpaired']),
                     color='success' if not totals['unpaired'] else 'danger', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Voucher Type',
                rows=by_journal,
                columns=BREAKDOWN_COLUMNS,
                chart=chart('bar', 'journal', 'value', title='Reversed value by voucher type'),
                share_column='value',
                totals={'count': 'sum', 'value': 'sum'},
            ),
            table_section(
                header='Reversed & Archived Vouchers',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'value': 'sum'},
                empty_text='No voucher was reversed or archived in this period.',
            ),
            note_section(
                'A reversed voucher and its mirror both remain in the ledger and both count '
                'towards every balance — that is what makes the pair net to zero. Neither is '
                'deleted, so no balance changes when a reversal is made; only the two documents '
                'appear. An "unpaired" reversal is one whose mirror could not be found, which '
                'should not happen and is worth investigating.',
                header='How a reversal affects the ledger'),
        ]

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _rows(originals, mirrors):
        rows, by_journal = [], {}
        totals = {'reversed': 0, 'archived': 0, 'value': ZERO, 'unpaired': 0}

        for entry in originals:
            value = entry.value_total or ZERO
            journal_name = getattr(entry.journal, 'name', '') or ''
            is_reversed = entry.status == REVERSED.upper()
            mirror = mirrors.get(entry.pk) if is_reversed else None

            if is_reversed:
                totals['reversed'] += 1
                if mirror is None:
                    totals['unpaired'] += 1
            else:
                totals['archived'] += 1

            rows.append({
                'date': entry.date,
                'doc_no': entry.doc_no or '',
                'journal': journal_name,
                'outcome': REVERSED if is_reversed else ARCHIVED,
                'narration': entry.narration or '',
                'reversal_doc_no': (mirror.doc_no if mirror else
                                    (UNPAIRED if is_reversed else '')),
                'reversal_date': mirror.date if mirror else None,
                'lag_days': (mirror.date - entry.date).days if mirror else None,
                'value': value,
            })

            totals['value'] += value
            bucket = by_journal.setdefault(journal_name, {'journal': journal_name,
                                                          'count': 0, 'value': ZERO})
            bucket['count'] += 1
            bucket['value'] += value

        return rows, totals, sorted(by_journal.values(), key=lambda entry: -entry['value'])


def _mirrors_for(originals):
    """
    ``{original_id: mirror_entry}`` in one query.

    The link runs the other way — the mirror carries ``reversal_of`` — so the mirrors are fetched
    by that FK rather than walked from each original.
    """
    if not originals:
        return {}
    rows = JournalEntry.objects.filter(
        reversal_of_id__in=[entry.pk for entry in originals]
    ).only('id', 'doc_no', 'date', 'reversal_of_id')
    return {row.reversal_of_id: row for row in rows}
