"""
Input VAT and withholding tax (AIT) registers.

Both are the same report over a different column of the vendor bill, so they are one module with
two thin subclasses rather than two near-identical files. They wrap
``procurement.reports.payables.utils.PayablesReportUtils.vat_report`` / ``.ait_report``.

Together they replace the Input VAT and AIT Withheld tabs of the retired Payables Reports page —
and unlike that page, they export, which is the whole point of a tax register: it exists to be
handed to someone.

Scope note
----------
The source reads posted **vendor bills** only. Withholding deducted at payment time
(``Payment.withheld_ait``) is a separate event on a separate document and is not included here;
the Payment Register covers it. The report says so on its face rather than leaving a reader to
assume this is the whole of the company's AIT.
"""

from procurement.reports.payables.utils import PayablesReportUtils

from ..base import (
    BASE_CURRENCY_NOTE, FMT_INT, FMT_MONEY, ZERO,
    BaseAccountingReport, card, cards_section, chart, breakdown_section, column, fmt_date,
    fmt_int, fmt_number, info_section, note_section, table_section,
)

DETAIL_COLUMNS = [
    column('supplier_name', 'Supplier', width=2.6, excel_width=40),
    column('bill_count', 'Bills', FMT_INT, width=0.8),
    column('amount', 'Amount', FMT_MONEY, width=1.4),
]

BREAKDOWN_COLUMNS = [
    column('supplier_name', 'Supplier', width=2.4, excel_width=36),
    column('amount', 'Amount', FMT_MONEY, width=1.4),
]


class _BaseTaxRegisterReport(BaseAccountingReport):
    """Shared body; subclasses name the source method and the wording."""

    SOURCE_METHOD = None
    TAX_LABEL = ''
    SCOPE_NOTE = ''

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        date_from, date_to = ctx.date_range(params, company)
        party = ctx.resolve_subsidiary_entity(params, company)
        supplier_id = _supplier_id_of(party)

        source = getattr(PayablesReportUtils(self.request), self.SOURCE_METHOD)
        data = source(date_from=date_from, date_to=date_to, supplier_id=supplier_id)

        rows = data['rows']
        total = data['total']
        ranked = sorted(rows, key=lambda entry: -entry['amount'])

        info = {
            'company': company.company_name,
            'tax': self.TAX_LABEL,
            'period': f'{fmt_date(date_from)} → {fmt_date(date_to)}',
            'supplier': party.display_name if party else 'All Suppliers',
            'basis': 'Posted vendor bills, by supplier invoice date',
        }

        sections = [
            cards_section([
                card('Suppliers', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Bills', fmt_int(sum(row['bill_count'] for row in rows)), color='info',
                     fmt='int'),
                card(f'Total {self.TAX_LABEL}', fmt_number(total), color='success',
                     excel_sum='amount'),
                card('Largest Supplier', fmt_number(ranked[0]['amount'] if ranked else ZERO),
                     color='warning'),
            ]),
            info_section(info),
            breakdown_section(
                header=f'{self.TAX_LABEL} by Supplier',
                rows=ranked[:20],
                columns=BREAKDOWN_COLUMNS,
                chart=chart('bar', 'supplier_name', 'amount',
                            title=f'{self.TAX_LABEL} by supplier'),
                share_column='amount',
            ),
            table_section(
                header=f'{self.TAX_LABEL} Register',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'bill_count': 'sum', 'amount': 'sum'},
                empty_text=f'No {self.TAX_LABEL.lower()} was recorded in this period.',
            ),
            note_section(self.SCOPE_NOTE, header='What this covers'),
            note_section(BASE_CURRENCY_NOTE),
        ]

        return {
            'company': company,
            'sub_title': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'sections': sections,
        }


class VATRegisterReport(_BaseTaxRegisterReport):
    REPORT_NAME = 'Input VAT Register'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Input VAT'
    SOURCE_METHOD = 'vat_report'
    TAX_LABEL = 'Input VAT'
    SCOPE_NOTE = (
        'Input VAT charged on posted vendor bills, grouped by supplier and dated by the '
        'supplier\'s invoice date. Bills that are still in draft or pending approval are not '
        'included, because the VAT on them is not yet recoverable.')


class AITRegisterReport(_BaseTaxRegisterReport):
    REPORT_NAME = 'Withholding Tax (AIT) Register'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'AIT Withheld'
    SOURCE_METHOD = 'ait_report'
    TAX_LABEL = 'AIT Withheld'
    SCOPE_NOTE = (
        'Advance income tax withheld on posted vendor bills, grouped by supplier and dated by '
        'the supplier\'s invoice date. Tax withheld at the moment of payment rather than at '
        'billing is recorded on the payment document instead and is not included here — see the '
        'Payment Register for that. Treat this as the bill-side register, not as the whole of '
        'the company\'s withholding.')


def _supplier_id_of(party):
    if party is None or (party.entity_type or '').upper() != 'SUPPLIER':
        return None
    return str(party.object_id) if party.object_id else None
