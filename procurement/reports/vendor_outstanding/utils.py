"""
B3 — Outstanding Vendor Balances.

A section-report wrapper around ``procurement.reports.payables.utils
.PayablesReportUtils.ap_aging`` — reuses its aging-bucket logic (real AP from
posted vendor bills + GR-IR received-not-invoiced) rather than recomputing
it, so this report and the legacy ``/reports/payables-report/`` endpoint can
never disagree on a number. That legacy JSON-only endpoint is left in place;
this just gives the same computation a filterable hub entry with PDF/Excel.

An "as at" date in the past is the position as it stood then, not today's balances re-aged:
the aging and the advances / credits columns are both rebuilt from dated documents
(``payables.as_of``).
"""

from ..base import (
    FMT_MONEY, BaseProcurementReport,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, table_section,
)

BUCKET_LABELS = {
    'current': 'Current', '1_30': '1-30 Days', '31_60': '31-60 Days',
    '61_90': '61-90 Days', '90_plus': '90+ Days',
}

DETAIL_COLUMNS = [
    column('supplier_name', 'Vendor', width=1.8, excel_width=30),
    column('ap_current', BUCKET_LABELS['current'], FMT_MONEY, width=1.0),
    column('ap_1_30', BUCKET_LABELS['1_30'], FMT_MONEY, width=1.0),
    column('ap_31_60', BUCKET_LABELS['31_60'], FMT_MONEY, width=1.0),
    column('ap_61_90', BUCKET_LABELS['61_90'], FMT_MONEY, width=1.0),
    column('ap_90_plus', BUCKET_LABELS['90_plus'], FMT_MONEY, width=1.0),
    column('invoiced_ap_total', 'Invoiced AP Total', FMT_MONEY, width=1.2),
    column('gr_ir_total', 'GR-IR (Received, Not Invoiced)', FMT_MONEY, width=1.3),
    column('grand_total', 'Total Outstanding', FMT_MONEY, width=1.3,
           formula='={invoiced_ap_total}+{gr_ir_total}'),
    # Money the vendor already holds: open advances + credits they owe back (see B8).
    column('advances_credits', 'Advances & Credits Held', FMT_MONEY, width=1.2),
    column('net_position', 'Net Position', FMT_MONEY, width=1.2,
           formula='={grand_total}-{advances_credits}'),
]


class VendorOutstandingReport(BaseProcurementReport):

    REPORT_NAME = 'Outstanding Vendor Balances'
    IS_LANDSCAPE = False
    SHEET_TITLE = 'Vendor Outstanding'

    def build(self, params):
        from procurement.reports.payables.utils import PayablesReportUtils

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendor = ctx.resolve_vendor(params, company)
        as_of = ctx.as_of(params)

        data = PayablesReportUtils(self.request).ap_aging(
            as_of=as_of, supplier_id=str(vendor.pk) if vendor else None)

        # Advances / AP credits the vendor held at the same date (see B8), from dated documents.
        from procurement.reports.payables.as_of import credit_balances_as_of
        held = {}
        for credit, _adjusted, _refunded, balance in credit_balances_as_of(
                company, as_of, suppliers=[vendor] if vendor else None):
            if balance > 0:
                key = str(credit.supplier_id)
                held[key] = held.get(key, 0) + balance * (credit.fx_rate or 1)

        rows = []
        for r in data['rows']:
            rows.append({
                'supplier_name': r['supplier_name'] or '— (unnamed)',
                'ap_current': r['invoiced_ap']['current'],
                'ap_1_30': r['invoiced_ap']['1_30'],
                'ap_31_60': r['invoiced_ap']['31_60'],
                'ap_61_90': r['invoiced_ap']['61_90'],
                'ap_90_plus': r['invoiced_ap']['90_plus'],
                'invoiced_ap_total': r['invoiced_ap_total'],
                'gr_ir_total': r['gr_ir_total'],
                'grand_total': r['invoiced_ap_total'] + r['gr_ir_total'],
                'advances_credits': held.get(r['supplier_id'], 0),
                'net_position': r['invoiced_ap_total'] + r['gr_ir_total'] - held.get(r['supplier_id'], 0),
            })

        totals = data['totals']

        info = {
            'company': company.company_name,
            'as_of': fmt_date(as_of),
            'vendor': vendor.supplier_name if vendor else 'All Vendors',
            'basis': 'Bills, receipts, payments and credits dated on or before the "as at" date',
        }

        sections = [
            cards_section([
                card('Vendors with a Balance', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Invoiced AP (Outstanding)', fmt_number(totals['invoiced_ap_total']), color='info',
                     excel_sum='invoiced_ap_total'),
                card('GR-IR (Received, Not Invoiced)', fmt_number(totals['gr_ir_total']), color='warning',
                     excel_sum='gr_ir_total'),
                card('Total Outstanding', fmt_number(totals['grand_total']), color='danger'),
            ]),
            info_section(info),
            table_section(
                header='Outstanding Vendor Balances — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={
                    'ap_current': 'sum', 'ap_1_30': 'sum', 'ap_31_60': 'sum', 'ap_61_90': 'sum',
                    'ap_90_plus': 'sum', 'invoiced_ap_total': 'sum', 'gr_ir_total': 'sum',
                    'grand_total': 'sum', 'advances_credits': 'sum', 'net_position': 'sum',
                },
                empty_text='No vendor has an outstanding balance as at the selected date.',
            ),
        ]

        sub_title = f'As at {fmt_date(as_of)}'
        return {'company': company, 'sub_title': sub_title, 'sections': sections}
