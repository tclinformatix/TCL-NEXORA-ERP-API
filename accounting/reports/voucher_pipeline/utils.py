"""
Draft & Pending Voucher Register — everything not yet in the ledger, and who is holding it.

Unposted vouchers are the usual reason a period cannot be closed, and the usual reason a manager
thinks a cost has been recorded when it has not. This report lists every voucher still in DRAFT,
SUBMITTED or RESUBMITTED, how old it is, and which approval layer and approver it is sitting
with.

Reaching the approval rows
---------------------------
``ERPSignatoryApproval`` cannot be joined to from a voucher — it is a generic relation reached
only by filtering on ``(task_content_type, task_object_id)``, where ``task_object_id`` is a
``CharField`` holding the stringified UUID. It is fetched here in one query for every voucher on
the page and matched up in Python, the same shape as
``procurement.reports.base.domain.po_signatory_approvals_for``.

``ERPSignatoryApproval.objects`` is a ``CurrentRoundManager`` — it already hides superseded
rounds, which is what "who is it with *now*" means. A rejected-then-resubmitted voucher shows its
current round here; its history is in the audit trail report.
"""

from datetime import date

from django.contrib.contenttypes.models import ContentType
from django.db.models import Count, DecimalField, Q, Sum
from django.db.models.functions import Coalesce

from accounting.models import JournalEntry
from system_manager.signatory_layer.models import ERPSignatoryApproval

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, UNPOSTED_STATUSES, ZERO,
    BaseAccountingReport, card, cards_section, chart, breakdown_section, column, fmt_date,
    fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.domain import coa_scope_q

DETAIL_COLUMNS = [
    column('date', 'Voucher Date', FMT_DATE, width=0.9, excel_width=13),
    column('doc_no', 'Voucher No', width=1.1, excel_width=20),
    column('journal', 'Voucher Type', width=1.2, excel_width=20),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('age_days', 'Age (days)', FMT_INT, width=0.75),
    column('layer', 'Approval Layer', width=1.2, excel_width=22),
    column('approver', 'With', width=1.5, excel_width=26),
    column('pending_days', 'Days Pending', FMT_INT, width=0.8),
    column('narration', 'Narration', width=2.2, excel_width=40),
    column('debit', 'Value', FMT_MONEY, width=1.1),
]

AGE_COLUMNS = [
    column('bucket', 'Age', width=1.4, excel_width=20),
    column('vouchers', 'Vouchers', FMT_INT, width=0.8),
    column('debit', 'Value', FMT_MONEY, width=1.3),
]

#: Ageing buckets, as (label, inclusive upper bound in days). ``None`` is the open-ended bucket.
AGE_BUCKETS = (('0–7 days', 7), ('8–30 days', 30), ('31–60 days', 60),
               ('61–90 days', 90), ('Over 90 days', None))

NOT_SUBMITTED = 'Not submitted'


class VoucherPipelineReport(BaseAccountingReport):

    REPORT_NAME = 'Draft & Pending Vouchers'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Pending Vouchers'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        scope = ctx.resolve_coa_scope(params, company)
        date_from, date_to = ctx.date_range(params, company)
        journal = ctx.resolve_journal(params, company)
        status = (params.get('status') or '').strip().upper()
        search = (params.get('search') or '').strip()

        statuses = [status] if status in UNPOSTED_STATUSES else list(UNPOSTED_STATUSES)

        money = DecimalField(max_digits=30, decimal_places=6)
        queryset = (JournalEntry.objects.filter(company=company, status__in=statuses)
                    .filter(coa_scope_q(scope))
                    .filter(date__gte=date_from, date__lte=date_to)
                    .select_related('journal', 'period'))
        if journal:
            queryset = queryset.filter(journal=journal)
        if search:
            queryset = queryset.filter(
                Q(doc_no__icontains=search) | Q(reference__icontains=search)
                | Q(narration__icontains=search))
        queryset = queryset.annotate(
            debit_total=Coalesce(Sum('lines__debit'), ZERO, output_field=money),
            line_count=Count('lines', distinct=True),
        ).order_by('date', 'doc_no')

        entries = list(queryset)
        approvals = _current_approvals(entries)
        rows, totals, ageing = self._rows(entries, approvals)

        info = {
            'company': company.company_name,
            'chart_of_accounts': ctx.coa_scope_label(scope),
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'voucher_type': journal.name if journal else 'All Voucher Types',
            'status': status or 'Draft, Submitted and Resubmitted',
            'search': search or '—',
        }

        sections = [
            cards_section([
                card('Pending Vouchers', fmt_int(len(entries)), color='primary', fmt='int'),
                card('Total Value', fmt_number(totals['debit']), color='warning',
                     excel_sum='debit'),
                card('Awaiting Approval', fmt_int(totals['awaiting']), color='info', fmt='int'),
                card('Never Submitted', fmt_int(totals['not_submitted']), color='muted',
                     fmt='int'),
                card('Older Than 30 Days', fmt_int(totals['stale']),
                     color='danger' if totals['stale'] else 'success', fmt='int'),
                card('Oldest (days)', fmt_int(totals['oldest']), color='muted', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Age',
                rows=ageing,
                columns=AGE_COLUMNS,
                chart=chart('bar', 'bucket', 'debit', title='Pending value by age'),
                share_column='debit',
                totals={'vouchers': 'sum', 'debit': 'sum'},
            ),
            table_section(
                header='Pending Vouchers',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'debit': 'sum'},
                empty_text='Nothing is pending — every voucher in this period is posted.',
            ),
            note_section(
                'Value is the voucher\'s total debit. These vouchers are NOT in the general '
                'ledger: they appear in no balance, statement or trial balance unless a report '
                'is run with "Include unposted vouchers" switched on. A period cannot be closed '
                'cleanly while this list is non-empty.',
                header='Why this matters'),
        ]

        return {
            'company': company,
            'sub_title': f'Raised {fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }

    @staticmethod
    def _rows(entries, approvals):
        today = date.today()
        rows = []
        totals = {'debit': ZERO, 'awaiting': 0, 'not_submitted': 0, 'stale': 0, 'oldest': 0}
        buckets = {label: {'bucket': label, 'vouchers': 0, 'debit': ZERO}
                   for label, _ in AGE_BUCKETS}

        for entry in entries:
            debit = entry.debit_total or ZERO
            age = (today - entry.date).days
            approval = approvals.get(str(entry.pk))

            if approval:
                totals['awaiting'] += 1
                layer = getattr(approval.layer, 'name', None) or approval.role_type or '—'
                approver = approval.approver_name or approval.role_type or '—'
                pending_days = (today - approval.created_at.date()).days
            else:
                totals['not_submitted'] += 1
                layer = approver = NOT_SUBMITTED
                pending_days = age

            rows.append({
                'date': entry.date,
                'doc_no': entry.doc_no or '(unnumbered)',
                'journal': getattr(entry.journal, 'name', '') or '',
                'status': entry.status,
                'age_days': age,
                'layer': layer,
                'approver': approver,
                'pending_days': pending_days,
                'narration': entry.narration or '',
                'debit': debit,
            })

            totals['debit'] += debit
            totals['oldest'] = max(totals['oldest'], age)
            if age > 30:
                totals['stale'] += 1

            bucket = buckets[_bucket_of(age)]
            bucket['vouchers'] += 1
            bucket['debit'] += debit

        return rows, totals, [buckets[label] for label, _ in AGE_BUCKETS
                              if buckets[label]['vouchers']]


def _current_approvals(entries):
    """
    ``{voucher_id_str: ERPSignatoryApproval}`` for the layer each voucher is waiting on.

    One query for the whole page. Where several layers are pending on one voucher, the lowest
    sequence is the one it is actually with — the later layers cannot act until it does.
    """
    if not entries:
        return {}
    content_type = ContentType.objects.get_for_model(JournalEntry)
    rows = (ERPSignatoryApproval.objects
            .filter(task_content_type=content_type,
                    task_object_id__in=[str(entry.pk) for entry in entries],
                    status='Pending')
            .select_related('layer')
            .order_by('task_object_id', 'sequence'))
    current = {}
    for row in rows:
        current.setdefault(row.task_object_id, row)
    return current


def _bucket_of(age):
    for label, upper in AGE_BUCKETS:
        if upper is None or age <= upper:
            return label
    return AGE_BUCKETS[-1][0]
