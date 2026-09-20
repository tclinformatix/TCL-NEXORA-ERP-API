"""
B6 — Bill-wise Payment History.

Every posted vendor bill in the filters with what was paid on it, when, how (payment no, method,
cheque, oldest-first or by hand), what advances were adjusted, what debit notes credited, and what
is still owed — first as one summary row per bill, then each bill's full settlement story with
the running balance (the handwritten column of the paper R/A bill).

Project / item-category filters keep a bill when any of its lines fall in scope. Because money is
paid against the whole bill, the "in scope" columns attribute it pro rata to the lines in scope
(see ``base.payables_scope``); the per-bill story always shows the bill's own amounts.
"""
from datetime import date
from decimal import Decimal

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number,
    group_row, info_section, note_section, subtotal_row, table_section,
)
from ..base.payables_scope import BillScope

MAX_BILLS = 1500

SUMMARY_COLUMNS = [
    column('bill_no', 'Bill No', width=1.1, excel_width=20),
    column('vendor', 'Vendor', width=1.4, excel_width=26),
    column('po_no', 'PO No', width=1.0, excel_width=18),
    column('invoice_no', 'Invoice No', width=1.0, excel_width=16),
    column('invoice_date', 'Invoice Date', FMT_DATE, width=0.8),
    column('age_days', 'Age (days)', FMT_INT, width=0.6),
    column('total', 'Bill Total', FMT_MONEY, width=1.0),
    column('paid', 'Paid', FMT_MONEY, width=1.0),
    column('adjusted', 'Advance Adjusted', FMT_MONEY, width=1.0),
    column('credited', 'Debit Notes', FMT_MONEY, width=0.9),
    column('open', 'Open', FMT_MONEY, width=1.0),
    column('last_paid', 'Last Paid', FMT_DATE, width=0.8),
    column('payment_status', 'Status', width=0.9, align='center', excel_width=16),
]
SCOPE_COLUMNS = [
    column('share', 'In-scope Share', FMT_PERCENT, width=0.7),
    column('scoped_total', 'Total in Scope', FMT_MONEY, width=1.0),
    column('scoped_open', 'Open in Scope', FMT_MONEY, width=1.0),
]
HISTORY_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.8),
    column('kind', 'What', width=0.9, excel_width=16),
    column('document', 'Document', width=1.2, excel_width=22),
    column('description', 'Details', width=2.2, excel_width=44),
    column('amount', 'Amount', FMT_MONEY, width=1.0),
    column('balance', 'Balance Owed', FMT_MONEY, width=1.0),
]
KIND_LABEL = {'BILL': 'Bill', 'PAYMENT': 'Payment', 'ADJUSTMENT': 'Advance adjusted',
              'DEBIT_NOTE': 'Debit note', 'REVERSAL': 'Reversal'}


class BillPaymentHistoryReport(BaseProcurementReport):

    REPORT_NAME = 'Bill-wise Payment History'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Bill Payment History'

    def build(self, params):
        from procurement.vendor_bill.models import VendorBill, BillStatus
        from procurement.vendor_advance.utils.bill_history import bill_settlement_history

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendors = ctx.resolve_vendors(params, company)
        projects = ctx.resolve_projects(params, company)
        categories = ctx.resolve_item_categories(params, company)
        item = ctx.resolve_item(params, company)
        date_from, date_to = ctx.date_range(params, default_days=365)
        payment_status = params.get('bill_payment_status')
        po_id = params.get('purchase_order')
        scope = BillScope(projects, categories, [item] if item else None)

        bills = VendorBill.objects.filter(
            company=company, status=BillStatus.POSTED,
            supplier_invoice_date__gte=date_from, supplier_invoice_date__lte=date_to,
        ).select_related('supplier', 'purchase_order', 'currency')
        if vendors:
            bills = bills.filter(supplier__in=vendors)
        if payment_status:
            bills = bills.filter(payment_status=payment_status)
        if po_id:
            bills = bills.filter(purchase_order_id=po_id)
        if params.get('search'):
            from django.db.models import Q
            term = params['search'].strip()
            bills = bills.filter(Q(bill_no__icontains=term) | Q(supplier_invoice_no__icontains=term)
                                 | Q(purchase_order__po_no__icontains=term))
        bills = bills.order_by('supplier__supplier_name', 'supplier_invoice_date', 'created_at')

        today = date.today()
        summary, history_rows, by_vendor = [], [], {}
        totals = {k: ZERO for k in ('total', 'paid', 'adjusted', 'credited', 'open', 'scoped_total', 'scoped_open',
                                    'scoped_paid', 'scoped_adjusted')}
        on_hold = 0
        count = 0
        for bill in bills.iterator(chunk_size=200):
            share = scope.share(bill)
            if scope.active and share <= ZERO:
                continue
            count += 1
            if count > MAX_BILLS:
                break
            story = bill_settlement_history(bill)
            paid_dates = [e['date'] for e in story['events'] if e['kind'] == 'PAYMENT']
            rate = bill.exchange_rate or Decimal('1')
            row = {
                'bill_no': bill.bill_no, 'vendor': bill.supplier.supplier_name,
                'po_no': getattr(bill.purchase_order, 'po_no', ''), 'invoice_no': bill.supplier_invoice_no,
                'invoice_date': bill.supplier_invoice_date,
                'age_days': (today - bill.supplier_invoice_date).days if bill.open_amount > ZERO else None,
                'total': (bill.total_payable or ZERO) * rate, 'paid': (bill.settled_amount or ZERO) * rate,
                'adjusted': (bill.advance_adjusted_amount or ZERO) * rate,
                'credited': (bill.credited_amount or ZERO) * rate, 'open': bill.open_amount * rate,
                'last_paid': date.fromisoformat(max(paid_dates)) if paid_dates else None,
                'payment_status': bill.get_payment_status_display() + (' · HOLD' if bill.payment_hold else ''),
                'share': share * 100, 'scoped_total': (bill.total_payable or ZERO) * rate * share,
                'scoped_open': bill.open_amount * rate * share,
                'scoped_paid': (bill.settled_amount or ZERO) * rate * share,
                'scoped_adjusted': (bill.advance_adjusted_amount or ZERO) * rate * share,
            }
            summary.append(row)
            on_hold += 1 if bill.payment_hold else 0
            for key in totals:
                totals[key] += row[key] or ZERO
            v = by_vendor.setdefault(row['vendor'], {'vendor': row['vendor'], 'bills': 0, 'total': ZERO,
                                                      'paid': ZERO, 'open': ZERO})
            v['bills'] += 1
            v['total'] += row['scoped_total']
            v['paid'] += (row['paid'] + row['adjusted'] + row['credited']) * share
            v['open'] += row['scoped_open']

            history_rows.append(group_row(
                f"{bill.bill_no} · {row['vendor']} · Inv {bill.supplier_invoice_no} · {fmt_date(bill.supplier_invoice_date)}"
                + (f" · PO {row['po_no']}" if row['po_no'] else ''), level=0))
            for event in story['events']:
                history_rows.append({
                    'date': date.fromisoformat(event['date']) if event['date'] else None,
                    'kind': KIND_LABEL.get(event['kind'], event['kind']), 'document': event['document'],
                    'description': event['description'], 'amount': Decimal(event['amount']),
                    'balance': Decimal(event['balance']),
                })
            for pending in story['pending']:
                history_rows.append({
                    'date': date.fromisoformat(pending['date']) if pending['date'] else None,
                    'kind': f"Pending ({pending['status'].title()})", 'document': pending['document'],
                    'description': 'Awaiting posting — holds part of the bill', 'amount': Decimal(pending['amount']),
                    'balance': None,
                })
            history_rows.append(subtotal_row('Still owed', {'balance': Decimal(story['closing_balance'])}))

        truncated = count > MAX_BILLS
        info = {
            'company': company.company_name,
            'period': f'{fmt_date(date_from)} to {fmt_date(date_to)} (invoice date)',
            'vendors': ', '.join(v.supplier_name for v in vendors) if vendors else 'All vendors',
        }
        scope_text = scope.describe(projects, categories)
        if item:
            scope_text = '; '.join(filter(None, [scope_text, f'Item: {item.name}']))
        if scope_text:
            info['scope'] = scope_text
        if truncated:
            info['note'] = f'Showing the first {MAX_BILLS:,} bills — narrow the filters for the rest.'

        cards = [
            card('Bills', fmt_int(len(summary)), color='primary', fmt='int'),
            card('Billed' + (' (in scope)' if scope.active else ''), fmt_number(totals['scoped_total']), color='info'),
            card('Open' + (' (in scope)' if scope.active else ''), fmt_number(totals['scoped_open']), color='danger'),
            card('Paid (cash)' + (' (in scope)' if scope.active else ''), fmt_number(totals['scoped_paid']),
                 color='success'),
            card('Advances Adjusted' + (' (in scope)' if scope.active else ''),
                 fmt_number(totals['scoped_adjusted']), color='secondary'),
        ]
        if on_hold:
            cards.append(card('Bills on Hold', fmt_int(on_hold), color='warning', fmt='int'))

        sections = [
            cards_section(cards),
            info_section(info),
        ]
        if scope.active:
            sections.append(note_section(
                'Payments, advance adjustments and debit notes settle a whole bill. The "in scope" figures '
                'attribute them to the selected projects / items in proportion to the bill lines that fall '
                'in scope (line total + VAT − AIT).', header='Pro-rata attribution'))
        sections += [
            breakdown_section(
                header='By Vendor', rows=sorted(by_vendor.values(), key=lambda r: -r['open']),
                columns=[column('vendor', 'Vendor', width=1.6, excel_width=28), column('bills', 'Bills', FMT_INT),
                         column('total', 'Billed', FMT_MONEY), column('paid', 'Settled', FMT_MONEY),
                         column('open', 'Open', FMT_MONEY)],
                chart=chart('bar', 'vendor', 'open', title='Open by Vendor'),
                totals={'bills': 'sum', 'total': 'sum', 'paid': 'sum', 'open': 'sum'},
            ),
            table_section(
                header='Bills — Summary', columns=SUMMARY_COLUMNS + (SCOPE_COLUMNS if scope.active else []),
                rows=summary,
                totals={k: 'sum' for k in ('total', 'paid', 'adjusted', 'credited', 'open')
                        } | ({'scoped_total': 'sum', 'scoped_open': 'sum'} if scope.active else {}),
                empty_text='No posted bills match the filters.',
            ),
            table_section(header='Settlement History per Bill', columns=HISTORY_COLUMNS, rows=history_rows,
                          grouped=True, serial=False, empty_text='No posted bills match the filters.'),
        ]
        return {'company': company, 'sub_title': f'{fmt_date(date_from)} – {fmt_date(date_to)}', 'sections': sections}
