"""
GR-IR Reconciliation — goods received against a purchase order but not yet invoiced.

The balance sitting in the GR-IR clearing account is a liability with no supplier invoice behind
it. It should clear as bills arrive; a line that has been open for months means either a bill was
never received or a receipt was never billed, and both are worth chasing before a period close.

Wraps ``procurement.reports.payables.utils.PayablesReportUtils.gr_ir_reconciliation``, which
already computes this — the same reuse ``procurement.reports.gr_ir_reconciliation`` makes.
Replaces the GR-IR tab of the retired Payables Reports page, with exports it never had.
"""

from procurement.reports.payables.utils import PayablesReportUtils

from ..base import (
    BASE_CURRENCY_NOTE, FMT_MONEY, ZERO,
    BaseAccountingReport, card, cards_section, chart, breakdown_section, column,
    fmt_int, fmt_number, info_section, note_section, sumif, table_section,
)

DETAIL_COLUMNS = [
    column('supplier_name', 'Supplier', width=1.8, excel_width=30),
    column('po_no', 'PO No', width=1.2, excel_width=20),
    column('grn_no', 'GRN No', width=1.2, excel_width=20),
    column('received', 'Received (Goods + Landed)', FMT_MONEY, width=1.3, excel_width=18),
    column('billed', 'Billed', FMT_MONEY, width=1.1),
    # Correct on every row of a flat table, and it makes the sheet recompute live.
    column('outstanding', 'Outstanding (GR-IR)', FMT_MONEY, width=1.3,
           formula='={received}-{billed}'),
    column('status', 'Payable Status', width=1.0, align='center', excel_width=16),
]

BREAKDOWN_COLUMNS = [
    column('supplier_name', 'Supplier', width=2.0, excel_width=30),
    column('outstanding', 'Outstanding', FMT_MONEY, width=1.4,
           excel_agg=sumif('supplier_name', 'supplier_name', 'outstanding')),
]


class GRIRReport(BaseAccountingReport):

    REPORT_NAME = 'GR-IR Reconciliation'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'GR-IR'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        party = ctx.resolve_subsidiary_entity(params, company)
        supplier_id = _supplier_id_of(party)

        data = PayablesReportUtils(self.request).gr_ir_reconciliation(supplier_id=supplier_id)
        rows = data['rows']
        totals = data['totals']

        by_supplier = {}
        for row in rows:
            bucket = by_supplier.setdefault(
                row['supplier_name'] or '(unnamed supplier)',
                {'supplier_name': row['supplier_name'] or '(unnamed supplier)',
                 'outstanding': ZERO})
            bucket['outstanding'] += row['outstanding']
        ranked = sorted(by_supplier.values(), key=lambda entry: -entry['outstanding'])

        info = {
            'company': company.company_name,
            'supplier': party.display_name if party else 'All Suppliers',
            'basis': 'Goods receipts matched against posted vendor bills',
        }

        sections = [
            cards_section([
                card('PO / GRN Pairs', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Total Received', fmt_number(totals['received']), color='info',
                     excel_sum='received'),
                card('Total Billed', fmt_number(totals['billed']), color='success',
                     excel_sum='billed'),
                card('Outstanding GR-IR', fmt_number(totals['outstanding']), color='warning',
                     excel_sum='outstanding'),
            ]),
            info_section(info),
            breakdown_section(
                header='Outstanding by Supplier',
                rows=ranked[:20],
                columns=BREAKDOWN_COLUMNS,
                chart=chart('bar', 'supplier_name', 'outstanding',
                            title='Uninvoiced receipts by supplier'),
                share_column='outstanding',
            ),
            table_section(
                header='GR-IR Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'received': 'sum', 'billed': 'sum', 'outstanding': 'sum'},
                empty_text='Every goods receipt has been fully invoiced.',
            ),
            note_section(
                'Outstanding is what has been received but not yet billed, and it is the balance '
                'that should be sitting in the GR-IR clearing account. Comparing this total '
                'against that account\'s balance in the Trial Balance is the reconciliation the '
                'report is named for — a difference means something posted to the clearing '
                'account outside the receipt-to-bill flow.',
                header='How to use this'),
            note_section(BASE_CURRENCY_NOTE),
        ]

        return {
            'company': company,
            'sub_title': 'Goods received vs invoiced',
            'sections': sections,
        }


def _supplier_id_of(party):
    if party is None or (party.entity_type or '').upper() != 'SUPPLIER':
        return None
    return str(party.object_id) if party.object_id else None
