"""
B8 — Vendor Advance Register & Aging.

Every advance paid to a supplier before billing, and every credit a supplier owes back (a debit
note beyond what the bill owed, a legacy unallocated payment), with what has been adjusted
against bills or refunded, what is left, and how long it has been open — aged current / 1-30 /
31-60 / 61-90 / 90+ days from the advance date. An old unused advance is money at risk.

Advances tied to a project are filtered by it; untied advances (no project) are included under
"— Untied" so a project filter never hides money the supplier could still set against it.
"""
from datetime import date

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseProcurementReport, ZERO,
    breakdown_section, card, cards_section, chart, column, fmt_date, fmt_int, fmt_number,
    info_section, table_section,
)

BUCKETS = [('current', 'Current', 0), ('1_30', '1-30 Days', 30), ('31_60', '31-60 Days', 60),
           ('61_90', '61-90 Days', 90), ('90_plus', '90+ Days', None)]

COLUMNS = [
    column('advance_no', 'Advance / Credit No', width=1.2, excel_width=22),
    column('vendor', 'Vendor', width=1.4, excel_width=26),
    column('kind', 'Kind', width=0.8, excel_width=14),
    column('source', 'Source', width=1.1, excel_width=22),
    column('document', 'From Document', width=1.1, excel_width=20),
    column('po_no', 'PO', width=0.9, excel_width=16),
    column('project', 'Project', width=0.9, excel_width=16),
    column('advance_date', 'Date', FMT_DATE, width=0.8),
    column('amount', 'Amount', FMT_MONEY, width=1.0),
    column('ait_withheld', 'AIT Withheld', FMT_MONEY, width=0.8),
    column('adjusted', 'Adjusted', FMT_MONEY, width=1.0),
    column('refunded', 'Refunded', FMT_MONEY, width=0.9),
    column('balance', 'Balance', FMT_MONEY, width=1.0),
    column('age_days', 'Age (days)', FMT_INT, width=0.6),
    column('status', 'Status', width=0.8, align='center', excel_width=14),
]


def _status_at_date(credit, adjusted, refunded, balance):
    """The credit's status as it stood at the report date (not today's)."""
    if balance <= ZERO:
        return 'Refunded' if refunded and not adjusted else 'Fully used'
    return 'Partially used' if (adjusted or refunded) else 'Open'


def _bucket(days):
    if days <= 0:
        return 'current'
    for key, _label, limit in BUCKETS[1:]:
        if limit is None or days <= limit:
            return key
    return '90_plus'


class VendorAdvanceRegisterReport(BaseProcurementReport):

    REPORT_NAME = 'Vendor Advance Register & Aging'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Vendor Advances'

    def build(self, params):
        from procurement.vendor_advance.models import VendorCreditKind
        from procurement.reports.payables.as_of import credit_balances_as_of
        from ..base import truthy

        ctx = self.ctx
        company = ctx.resolve_company(params)
        vendors = ctx.resolve_vendors(params, company)
        projects = ctx.resolve_projects(params, company)
        as_of = ctx.as_of(params)
        include_closed = truthy(params.get('include_closed'))

        # Balances as they stood at the date (adjustments / refunds after it not yet counted).
        entries = credit_balances_as_of(company, as_of, suppliers=vendors or None, projects=projects or None)
        entries.sort(key=lambda e: (e[0].supplier.supplier_name, e[0].advance_date))

        rows, by_vendor = [], {}
        aging = {key: ZERO for key, _, _ in BUCKETS}
        totals = {'advances': ZERO, 'credits': ZERO, 'over_90': ZERO}
        for credit, adjusted, refunded, own_balance in entries:
            if not include_closed and own_balance <= ZERO:
                continue
            rate = credit.fx_rate or 1
            balance = own_balance * rate
            age = (as_of - credit.advance_date).days
            rows.append({
                'advance_no': credit.advance_no, 'vendor': credit.supplier.supplier_name,
                'kind': 'Advance' if credit.kind == VendorCreditKind.ADVANCE else 'AP credit',
                'source': credit.get_source_display(),
                'document': (credit.source_payment.payment_no if credit.source_payment_id
                             else credit.source_bill.bill_no if credit.source_bill_id else '—'),
                'po_no': credit.purchase_order.po_no if credit.purchase_order_id else '—',
                'project': (credit.project.short_name or credit.project.project_name) if credit.project_id else '— Untied',
                'advance_date': credit.advance_date, 'amount': credit.amount * rate,
                'ait_withheld': (credit.ait_withheld or ZERO) * rate,
                'adjusted': adjusted * rate, 'refunded': refunded * rate,
                'balance': balance, 'age_days': age if balance > ZERO else None,
                'status': _status_at_date(credit, adjusted, refunded, own_balance),
            })
            if balance > ZERO:
                aging[_bucket(age)] += balance
                totals['advances' if credit.kind == VendorCreditKind.ADVANCE else 'credits'] += balance
                if age > 90:
                    totals['over_90'] += balance
                v = by_vendor.setdefault(credit.supplier.supplier_name, {'vendor': credit.supplier.supplier_name,
                                                                        **{k: ZERO for k, _, _ in BUCKETS}, 'total': ZERO})
                v[_bucket(age)] += balance
                v['total'] += balance

        info = {
            'company': company.company_name, 'as_of': fmt_date(as_of),
            'vendors': ', '.join(v.supplier_name for v in vendors) if vendors else 'All vendors',
            'projects': ', '.join(p.short_name or p.project_name for p in projects) + ' (plus untied advances)'
            if projects else 'All projects',
            'includes': 'Open, used and refunded' if include_closed else 'Open balances only',
        }
        sections = [
            cards_section([
                card('Open Advances', fmt_number(totals['advances']), color='primary'),
                card('Open AP Credits', fmt_number(totals['credits']), color='info'),
                card('Open over 90 Days', fmt_number(totals['over_90']), color='danger'),
                card('Vendors Holding Money', fmt_int(len(by_vendor)), color='secondary', fmt='int'),
            ]),
            info_section(info),
            breakdown_section(
                header='Aging of Open Balances',
                rows=[{'bucket': label, 'amount': aging[key]} for key, label, _ in BUCKETS],
                columns=[column('bucket', 'Age', width=1.2), column('amount', 'Balance', FMT_MONEY, width=1.2)],
                chart=chart('bar', 'bucket', 'amount', title='Open Advances & Credits by Age'),
                totals={'amount': 'sum'},
            ),
            breakdown_section(
                header='By Vendor',
                rows=sorted(by_vendor.values(), key=lambda r: -r['total']),
                columns=[column('vendor', 'Vendor', width=1.6, excel_width=28)]
                + [column(key, label, FMT_MONEY) for key, label, _ in BUCKETS]
                + [column('total', 'Total', FMT_MONEY)],
                totals={**{key: 'sum' for key, _, _ in BUCKETS}, 'total': 'sum'},
                empty_text='No vendor holds an open advance or credit.',
            ),
            table_section(header='Register', columns=COLUMNS, rows=rows,
                          totals={k: 'sum' for k in ('amount', 'ait_withheld', 'adjusted', 'refunded', 'balance')},
                          empty_text='No advances or credits match the filters.'),
        ]
        return {'company': company, 'sub_title': f'As at {fmt_date(as_of)}', 'sections': sections}
