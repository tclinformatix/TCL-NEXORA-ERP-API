"""
B5 — Vendor Statement of Account.

Per supplier: the balance brought forward at the start of the period, every bill, payment,
advance adjustment, debit note and refund in the period with a running balance, and the closing
balance — the statement a supplier and Accounts reconcile against each other.

Two tie-outs are shown so the numbers can be trusted rather than assumed:
  * Documents — the closing balance at today must equal open bills − open advances − open credits.
  * General ledger — AP minus Supplier Advance in the supplier's sub-ledger (posted vouchers).
    A difference here is usually a bill voucher still in Finance's approval queue; the
    ``reconcile_vendor_subledger`` command explains each one.

Vendor-wide by design: a statement split by project would no longer tie to the ledger, so the
project / item views live in the Bill-wise Payment History and Delivery-wise Bill Statement.
"""
from datetime import date

from ..base import (
    FMT_DATE, FMT_MONEY, BaseProcurementReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, group_row, info_section,
    note_section, subtotal_row, table_section,
)
from .ledger import statement, document_position, gl_position

MAX_VENDORS = 200

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('document', 'Document', width=1.2, excel_width=22),
    column('type', 'Type', width=0.9, excel_width=16),
    column('description', 'Description', width=2.4, excel_width=48),
    column('charge', 'Bills / Charges', FMT_MONEY, width=1.0),
    column('credit', 'Paid / Credited', FMT_MONEY, width=1.0),
    column('balance', 'Balance Owed', FMT_MONEY, width=1.1),
]


class VendorStatementReport(BaseProcurementReport):

    REPORT_NAME = 'Vendor Statement of Account'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Vendor Statement'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendors = ctx.resolve_vendors(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)

        if not vendors:
            # Every supplier with any bill, payment or credit on record.
            from procurement.vendor_bill.models import VendorBill
            from accounting.payment_management.models import Payment
            from procurement.vendor_advance.models import VendorAdvance
            ids = set(VendorBill.objects.filter(company=company).values_list('supplier_id', flat=True))
            ids |= set(Payment.objects.filter(company=company, supplier__isnull=False).values_list('supplier_id', flat=True))
            ids |= set(VendorAdvance.objects.filter(company=company).values_list('supplier_id', flat=True))
            vendors = list(ctx.company_vendors(company).filter(pk__in=ids).order_by('supplier_name')[:MAX_VENDORS])

        rows, summary = [], []
        totals = {'opening': ZERO, 'charge': ZERO, 'credit': ZERO, 'closing': ZERO}
        today = date.today()
        mismatches = 0
        for vendor in vendors:
            result = statement(company, vendor, date_from, date_to)
            if not result['rows'] and result['opening'] == ZERO:
                continue
            rows.append(group_row(vendor.supplier_name, level=0))
            rows.append({'date': date_from, 'document': '', 'type': 'Brought forward',
                         'description': f'Balance at {fmt_date(date_from)}', 'charge': None, 'credit': None,
                         'balance': result['opening']})
            rows.extend(result['rows'])
            rows.append(subtotal_row(f'{vendor.supplier_name} — closing', {
                'charge': result['charges'], 'credit': result['credits'], 'balance': result['closing']}))

            docs = document_position(company, vendor) if date_to >= today else None
            gl = gl_position(company, vendor, date_to)
            # Documents only describe today, so they tie out only when the period runs to today.
            docs_diff = (result['closing'] - docs) if docs is not None else None
            if docs_diff:
                mismatches += 1
            summary.append({
                'vendor': vendor.supplier_name, 'opening': result['opening'], 'charge': result['charges'],
                'credit': result['credits'], 'closing': result['closing'],
                'documents': docs, 'gl': gl, 'gl_diff': (result['closing'] - gl) if gl is not None else None,
            })
            for key in ('opening', 'charge', 'credit', 'closing'):
                totals[key] += summary[-1][key]

        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
            'vendors': ', '.join(v.supplier_name for v in vendors[:5]) + (' …' if len(vendors) > 5 else '')
            if params.get('vendors') or params.get('vendor') else 'All vendors with activity',
            'balance': 'Positive = owed to the vendor; negative = the vendor holds an advance / owes a credit',
        }

        sections = [
            cards_section([
                card('Vendors', fmt_int(len(summary)), color='primary', fmt='int'),
                card('Brought Forward', fmt_number(totals['opening']), color='secondary'),
                card('Billed in Period', fmt_number(totals['charge']), color='info'),
                card('Paid / Credited in Period', fmt_number(totals['credit']), color='success'),
                card('Closing Balance', fmt_number(totals['closing']), color='danger'),
            ]),
            info_section(info),
            table_section(
                header='Tie-out — statement vs documents vs general ledger',
                columns=[
                    column('vendor', 'Vendor', width=1.8, excel_width=30),
                    column('opening', 'Brought Forward', FMT_MONEY),
                    column('charge', 'Bills / Charges', FMT_MONEY),
                    column('credit', 'Paid / Credited', FMT_MONEY),
                    column('closing', 'Closing (Statement)', FMT_MONEY),
                    column('documents', 'Open Documents (today)', FMT_MONEY),
                    column('gl', 'GL: AP − Advance', FMT_MONEY),
                    column('gl_diff', 'Statement − GL', FMT_MONEY),
                ],
                rows=summary,
                totals={'opening': 'sum', 'charge': 'sum', 'credit': 'sum', 'closing': 'sum'},
                empty_text='No vendor has activity in the period.',
            ),
            note_section(
                'Open Documents is only shown when the period ends today. A Statement − GL difference is '
                'expected while a bill voucher waits in Finance\'s approval queue; run '
                'reconcile_vendor_subledger to see the explanation per vendor.'
                + (f' {mismatches} vendor(s) differ from their open documents — investigate.' if mismatches else ''),
                header='Reading the tie-out'),
            table_section(header='Statement of Account', columns=COLUMNS, rows=rows, grouped=True,
                          empty_text='No vendor has activity in the period.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}', 'sections': sections}
