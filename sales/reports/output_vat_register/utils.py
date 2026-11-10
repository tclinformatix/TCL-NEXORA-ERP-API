"""
Output VAT Register — the sales book (Mushak-6.2 layout): every posted invoice, debit note and
credit note with the buyer's BIN, Mushak-6.3 serial, taxable value, VAT and total, plus the VAT the
customer withheld at source (VDS certificates set against the invoice).

Base currency; credit notes negative. The VAT column ties to the output VAT account on the ledger
(the note at the foot gives the account's net credit for the same period).
"""
from django.contrib.contenttypes.models import ContentType
from django.db.models import Sum

from ..base import (
    FMT_DATE, FMT_MONEY, BaseSalesReport, ZERO,
    card, cards_section, column, fmt_date, fmt_int, fmt_number, info_section, note_section, table_section,
)
from ..base.documents import _m, billing_documents, without_document

COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('number', 'Document', width=1.1, excel_width=20),
    column('challan', 'Mushak-6.3 No', width=1.0, excel_width=18),
    column('kind_display', 'Type', width=0.8, excel_width=12),
    column('customer_name', 'Buyer', width=1.8, excel_width=30),
    column('customer_bin', 'Buyer BIN', width=1.0, excel_width=18),
    column('net', 'Taxable Value', FMT_MONEY, width=1.0),
    column('tax', 'Output VAT', FMT_MONEY, width=0.9),
    column('total', 'Total', FMT_MONEY, width=1.0, formula='={net}+{tax}'),
    column('vds', 'VDS Withheld', FMT_MONEY, width=0.9),
]


def _vds_by_invoice(invoice_ids):
    from sales.receivables.models import ARSettlement, SettlementSource, SettlementStatus
    from sales.sales_invoice.models import SalesInvoice
    if not invoice_ids:
        return {}
    rows = (ARSettlement.objects.filter(
        target_content_type=ContentType.objects.get_for_model(SalesInvoice), target_object_id__in=invoice_ids,
        source=SettlementSource.CERTIFICATE, status=SettlementStatus.ACTIVE, certificate__certificate_type='VDS')
        .values('target_object_id').annotate(t=Sum('amount')))
    return {r['target_object_id']: r['t'] or ZERO for r in rows}


def output_vat_accounts(company):
    """Every account output VAT posts to: each VAT_OUTPUT tax code's own account, else the configured one."""
    from accounting.models import Account
    from accounting.tax_management.models import TaxCode
    from sales.sales_setup.models import SalesAccountingConfig
    ids = set(TaxCode.objects.filter(company=company, tax_type='VAT_OUTPUT', gl_account__isnull=False)
              .values_list('gl_account_id', flat=True))
    config = SalesAccountingConfig.objects.filter(company=company).first()
    if config and config.output_vat_account_id:
        ids.add(config.output_vat_account_id)
    return list(Account.objects.filter(pk__in=ids).order_by('code'))


def _ledger_vat(company, date_from, date_to):
    from accounting.models import JournalLine
    from accounting.reports.base.domain import balance_statuses
    accounts = output_vat_accounts(company)
    if not accounts:
        return None
    totals = JournalLine.objects.filter(
        entry__company=company, entry__status__in=balance_statuses(False), account__in=accounts,
        entry__date__gte=date_from, entry__date__lte=date_to).aggregate(d=Sum('debit'), c=Sum('credit'))
    return accounts, (totals['c'] or ZERO) - (totals['d'] or ZERO)


class OutputVATRegisterReport(BaseSalesReport):

    REPORT_NAME = 'Output VAT Register'
    SHEET_TITLE = 'Output VAT'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        customer = ctx.resolve_customer(params, company)
        date_from, date_to = ctx.date_range(params, default_days=30)
        rows = billing_documents(company, date_from, date_to, customer=customer)
        vds = _vds_by_invoice([r['id'] for r in rows if r['kind'] == 'invoice'])
        for row in rows:
            row['challan'] = getattr(row['obj'], 'vat_challan_no', '') or ''
            row['vds'] = _m(vds.get(row['id'], ZERO) * row['rate']) if row['kind'] == 'invoice' else ZERO
        rows = without_document(rows)

        totals = {key: sum((r[key] for r in rows), ZERO) for key in ('net', 'tax', 'total', 'vds')}
        sections = [
            cards_section([
                card('Documents', fmt_int(len(rows)), color='primary', fmt='int'),
                card('Taxable Value', fmt_number(totals['net']), color='info', excel_sum='net'),
                card('Output VAT', fmt_number(totals['tax']), color='danger', excel_sum='tax'),
                card('VDS Withheld', fmt_number(totals['vds']), color='warning', excel_sum='vds'),
            ]),
            info_section({
                'company': company.company_name,
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'buyer': customer.customer_name if customer else 'All buyers',
                'amounts': 'Base currency; credit notes negative',
            }),
            table_section(header='Sales book', columns=COLUMNS, rows=rows,
                          totals={'net': 'sum', 'tax': 'sum', 'total': 'sum', 'vds': 'sum'},
                          empty_text='No posted sales documents in this period.'),
        ]
        if customer is None:
            ledger = _ledger_vat(company, date_from, date_to)
            if ledger:
                accounts, amount = ledger
                names = ', '.join(f'{a.code} {a.name}' for a in accounts)
                sections.append(note_section(
                    f'Output VAT account(s) {names}, net credit for the period: '
                    f'{fmt_number(amount)}. Register VAT: {fmt_number(totals["tax"])}. '
                    f'Difference: {fmt_number(totals["tax"] - amount)}.',
                    header='Tie-out to the general ledger'))
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}',
                'sections': sections}
