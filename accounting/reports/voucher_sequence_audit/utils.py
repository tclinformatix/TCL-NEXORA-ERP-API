"""
Voucher Numbering Audit — gaps and duplicates in each voucher type's document number run.

``JournalSequence.next_doc_no`` issues numbers as ``{prefix}-{year}-{000001}`` under
``select_for_update``, so the run is dense by construction. A gap therefore means a number was
issued and its voucher never persisted — a rolled-back transaction, an abandoned draft that was
hard-deleted, or something written around the engine.

A gap is not evidence of wrongdoing on its own. It is, reliably, the first thing an auditor asks
about, and the answer is much easier to give in the week it happened than a year later. That is
what this report is for.

Every status is examined, unposted vouchers included: a number consumed by a draft is not a gap,
and treating it as one would produce a page of false alarms.
"""

import re
from collections import defaultdict

from accounting.models import JournalEntry

from ..base import (
    FMT_INT, BaseAccountingReport, card, cards_section, column, fmt_date, fmt_int,
    info_section, note_section, group_row, subtotal_row, table_section,
)
from ..base.domain import coa_scope_q

DETAIL_COLUMNS = [
    column('sequence', 'Number', width=1.4, excel_width=24),
    column('finding', 'Finding', width=1.1, align='center', excel_width=16),
    column('detail', 'Detail', width=3.4, excel_width=56),
    column('count', 'Occurrences', FMT_INT, width=0.9),
]

GAP = 'Gap'
DUPLICATE = 'Duplicate'
UNNUMBERED = 'Unnumbered'

#: ``{prefix}-{year}-{000001}`` — the shape ``JournalSequence.next_doc_no`` produces.
DOC_NO_PATTERN = re.compile(r'^(?P<stem>.+)-(?P<number>\d+)$')


class VoucherSequenceAuditReport(BaseAccountingReport):

    REPORT_NAME = 'Voucher Numbering Audit'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Numbering Audit'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        journal = ctx.resolve_journal(params, company)

        # Every status, deliberately: a number consumed by a draft or a reversed voucher is
        # accounted for, and excluding those statuses would report it as a gap.
        queryset = (JournalEntry.objects.filter(company=company)
                    .filter(coa_scope_q(scope))
                    .filter(date__gte=date_from, date__lte=date_to)
                    .select_related('journal'))
        if journal:
            queryset = queryset.filter(journal=journal)

        issued = list(queryset.values_list('journal__name', 'doc_no'))
        rows, totals = self._audit(issued)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'vouchers_examined': fmt_int(len(issued)),
        }

        clean = not (totals['gaps'] or totals['duplicates'] or totals['unnumbered'])

        sections = [
            cards_section([
                card('Vouchers Examined', fmt_int(len(issued)), color='primary', fmt='int'),
                card('Missing Numbers', fmt_int(totals['gaps']),
                     color='success' if not totals['gaps'] else 'danger', fmt='int'),
                card('Duplicate Numbers', fmt_int(totals['duplicates']),
                     color='success' if not totals['duplicates'] else 'danger', fmt='int'),
                card('Unnumbered Vouchers', fmt_int(totals['unnumbered']),
                     color='success' if not totals['unnumbered'] else 'warning', fmt='int'),
            ]),
            info_section(info),
            table_section(
                header='Findings',
                columns=DETAIL_COLUMNS,
                rows=rows,
                grouped=True,
                serial=False,
                empty_text='Every voucher number in this period is present exactly once.',
            ),
            note_section(
                'Numbers are issued densely by the voucher sequence, so a gap means a number was '
                'allocated and its voucher never saved — usually a rolled-back transaction. '
                'Vouchers of every status are counted here, including drafts and reversals, '
                'because those consume a number legitimately. A duplicate should be impossible '
                'and is worth escalating.'
                if not clean else
                'No gaps, duplicates or unnumbered vouchers were found in the selected period.',
                header='What a finding means'),
        ]

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _audit(issued):
        """
        Group numbers by ``(voucher type, stem)`` — prefix and year together — then look for
        holes and repeats in each run independently. Runs must not be mixed: two voucher types,
        or the same type across a year boundary, restart their numbering.
        """
        runs = defaultdict(lambda: defaultdict(int))
        unnumbered = defaultdict(int)

        for journal_name, doc_no in issued:
            journal_name = journal_name or 'Unassigned'
            if not doc_no:
                unnumbered[journal_name] += 1
                continue
            match = DOC_NO_PATTERN.match(doc_no.strip())
            if not match:
                # A number in some other shape cannot be sequence-checked, but it can still be
                # checked for duplication, so it is kept under its own literal stem.
                runs[(journal_name, doc_no.strip())][None] += 1
                continue
            runs[(journal_name, match.group('stem'))][int(match.group('number'))] += 1

        rows = []
        totals = {'gaps': 0, 'duplicates': 0, 'unnumbered': sum(unnumbered.values())}

        for (journal_name, stem), numbers in sorted(runs.items()):
            findings = []
            sequence_numbers = sorted(number for number in numbers if number is not None)

            for number, count in sorted(numbers.items(), key=lambda item: (item[0] is None, item[0])):
                if count > 1:
                    label = f'{stem}-{number:06d}' if number is not None else stem
                    findings.append({'sequence': label, 'finding': DUPLICATE,
                                     'detail': f'Issued to {count} vouchers.', 'count': count})
                    totals['duplicates'] += count - 1

            for missing in _gaps(sequence_numbers):
                findings.append({'sequence': f'{stem}-{missing:06d}', 'finding': GAP,
                                 'detail': 'Number allocated but no voucher exists for it.',
                                 'count': 1})
                totals['gaps'] += 1

            if not findings:
                continue
            label = f'{journal_name} — {stem}'
            rows.append(group_row(label, level=0,
                                  meta={'range': _range_label(sequence_numbers)}))
            rows.extend(findings)
            rows.append(subtotal_row(f'Findings — {label}',
                                     {'count': sum(item['count'] for item in findings)}, level=0))

        for journal_name, count in sorted(unnumbered.items()):
            rows.append(group_row(f'{journal_name} — unnumbered', level=0))
            rows.append({'sequence': '—', 'finding': UNNUMBERED,
                         'detail': 'Voucher saved without a document number.', 'count': count})
            rows.append(subtotal_row(f'Findings — {journal_name}', {'count': count}, level=0))

        return rows, totals


def _gaps(numbers):
    """Missing integers inside the observed run — never before its first or after its last."""
    if len(numbers) < 2:
        return []
    present = set(numbers)
    return [number for number in range(numbers[0], numbers[-1] + 1) if number not in present]


def _range_label(numbers):
    if not numbers:
        return '—'
    return f'{numbers[0]:06d} → {numbers[-1]:06d} ({len(numbers)} issued)'
