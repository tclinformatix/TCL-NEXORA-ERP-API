"""
Accounts Payable Ageing — what is owed to each supplier, and how old it is.

A section-report wrapper around ``procurement.reports.payables.utils.PayablesReportUtils
.ap_aging``, which already computes this correctly. Reusing that rather than re-deriving it is
the same choice ``procurement.reports.gr_ir_reconciliation`` made, and for the same reason: two
implementations of an ageing calculation is two answers to one question.

Two columns of liability, not one
----------------------------------
The source separates **invoiced AP** (a posted vendor bill, a real payable) from **GR-IR** (goods
received and not yet invoiced, sitting in the clearing account). They are different obligations
with different evidence behind them, so they are kept apart down the report and only added in the
grand total. A report that merged them would overstate what is actually billed and due.

This report replaces the AP Aging tab of the retired Payables Reports page, and unlike that page
it exports.
"""

from procurement.reports.payables.utils import AGING_BUCKETS, PayablesReportUtils

from ..base import (
    BASE_CURRENCY_NOTE, FMT_MONEY, ZERO,
    BaseAccountingReport, card, cards_section, chart, breakdown_section, column, fmt_date,
    fmt_int, fmt_number, info_section, note_section, table_section,
)

BUCKET_LABELS = {
    'current': 'Not yet due',
    '1_30': '1–30 days',
    '31_60': '31–60 days',
    '61_90': '61–90 days',
    '90_plus': 'Over 90 days',
}

BUCKET_KEYS = [key for key, _ in AGING_BUCKETS]

#: ``{invoiced_ap,gr_ir}`` × each bucket, flattened into one column key per cell.
def _key(kind, bucket):
    return f'{kind}_{bucket}'


DETAIL_COLUMNS = (
    [column('supplier_name', 'Supplier', width=2.2, excel_width=34)]
    + [column(_key('invoiced_ap', bucket), f'AP {BUCKET_LABELS[bucket]}', FMT_MONEY,
              width=1.0, excel_width=15)
       for bucket in BUCKET_KEYS]
    + [column('invoiced_ap_total', 'AP Total', FMT_MONEY, width=1.1,
              formula='=' + '+'.join('{' + _key('invoiced_ap', b) + '}' for b in BUCKET_KEYS))]
    + [column('gr_ir_total', 'GR-IR (uninvoiced)', FMT_MONEY, width=1.2, excel_width=18)]
    + [column('total', 'Total Owed', FMT_MONEY, width=1.2,
              formula='={invoiced_ap_total}+{gr_ir_total}')]
)

BREAKDOWN_COLUMNS = [
    column('bucket', 'Age', width=1.4, excel_width=20),
    column('invoiced_ap', 'Invoiced AP', FMT_MONEY, width=1.2),
    column('gr_ir', 'GR-IR', FMT_MONEY, width=1.2),
    column('total', 'Total', FMT_MONEY, width=1.2, formula='={invoiced_ap}+{gr_ir}'),
]


class APAgingReport(BaseAccountingReport):

    REPORT_NAME = 'Accounts Payable Ageing'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'AP Ageing'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        as_of = ctx.as_of(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)

        # The source keys its supplier filter on the supplier's own id. A party filter is only
        # meaningful here when it points at a supplier, so anything else is simply not applied
        # rather than silently returning nothing.
        supplier_id = _supplier_id_of(party)

        data = PayablesReportUtils(self.request).ap_aging(
            as_of=as_of, supplier_id=supplier_id)

        rows = [_row(entry) for entry in data['rows']]
        totals = data['totals']

        info = {
            'company': company.company_name,
            'as_at': fmt_date(as_of),
            'supplier': party.display_name if party else 'All Suppliers',
            'basis': 'Posted vendor bills (invoiced AP) and unbilled goods receipts (GR-IR)',
        }

        ageing = [
            {'bucket': BUCKET_LABELS[bucket],
             'invoiced_ap': totals['invoiced_ap'][bucket],
             'gr_ir': totals['gr_ir'][bucket],
             'total': totals['invoiced_ap'][bucket] + totals['gr_ir'][bucket]}
            for bucket in BUCKET_KEYS
        ]
        overdue = sum((totals['invoiced_ap'][bucket] + totals['gr_ir'][bucket]
                       for bucket in BUCKET_KEYS if bucket != 'current'), ZERO)

        sections = [
            cards_section([
                card('Suppliers With a Balance', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Invoiced AP', fmt_number(totals['invoiced_ap_total']), color='warning',
                     excel_sum='invoiced_ap_total'),
                card('GR-IR (Uninvoiced)', fmt_number(totals['gr_ir_total']), color='info',
                     excel_sum='gr_ir_total'),
                card('Total Owed', fmt_number(totals['grand_total']), color='danger',
                     excel_sum='total'),
                card('Overdue', fmt_number(overdue),
                     color='danger' if overdue else 'success'),
            ]),
            info_section(info),
            breakdown_section(
                header='By Age',
                rows=ageing,
                columns=BREAKDOWN_COLUMNS,
                chart=chart('bar', 'bucket', 'total', title='Payable value by age'),
                share_column='total',
                totals={'invoiced_ap': 'sum', 'gr_ir': 'sum', 'total': 'sum'},
            ),
            table_section(
                header='Payables by Supplier',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={key: 'sum' for key in
                        [_key('invoiced_ap', b) for b in BUCKET_KEYS]
                        + ['invoiced_ap_total', 'gr_ir_total', 'total']},
                empty_text='No supplier has an outstanding balance at the selected date.',
            ),
            note_section(
                'Invoiced AP is what a posted vendor bill makes legally due. GR-IR is goods '
                'received against a purchase order but not yet invoiced — a real obligation, but '
                'one with no supplier invoice behind it yet, so it is shown separately and only '
                'combined in the total. Age is measured from the document date.',
                header='Why the two columns are kept apart'),
            note_section(BASE_CURRENCY_NOTE),
        ]

        return {
            'company': company,
            'sub_title': f'As at {fmt_date(as_of)}',
            'sections': sections,
        }


def _row(entry):
    """One supplier's buckets flattened into the column keys the table declares."""
    row = {
        'supplier_name': entry['supplier_name'] or '(unnamed supplier)',
        'invoiced_ap_total': entry['invoiced_ap_total'],
        'gr_ir_total': entry['gr_ir_total'],
        'total': entry['invoiced_ap_total'] + entry['gr_ir_total'],
    }
    for bucket in BUCKET_KEYS:
        row[_key('invoiced_ap', bucket)] = entry['invoiced_ap'][bucket]
    return row


def _supplier_id_of(party):
    """
    A ``SubsidiaryEntity`` of type SUPPLIER points at the ``Supplier`` row this report filters on.
    Any other party type has no meaning for accounts payable and is ignored rather than being
    passed through as an id that matches nothing.
    """
    if party is None or (party.entity_type or '').upper() != 'SUPPLIER':
        return None
    return str(party.object_id) if party.object_id else None
