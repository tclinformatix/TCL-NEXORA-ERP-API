"""
B4 — Open Commitments (Encumbrance).

The obligation already entered into but not yet a cost. Three kinds, banded
separately because they sit at different points in the procure-to-pay chain and
a single total would hide which stage is stuck:

* **Ordered not received** — a purchase order line whose received quantity is
  short of what was ordered. Money committed, goods still owed.
* **Received not billed (GR/IR)** — goods in, invoice not yet matched. This is
  the accrual the period-end close depends on.
* **Open subcontract work orders** — awarded value with the work order still
  live.

Aged from the order date, because a commitment's age is what makes it worth
chasing.
"""

from datetime import date

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_NUMBER, BaseProjectReport, ZERO,
    breakdown_section, card, cards_section, chart, column, dec, fmt_date, fmt_int,
    fmt_number, group_row, info_section, note_section, project_scope,
    subtotal_row, table_section, top_n,
)
from ..catalogue.registry import window_days

ORDERED, GRIR, SUBCONTRACT = ('Ordered, not received',
                              'Received, not billed (GR/IR)',
                              'Open subcontract work orders')

AGE_BUCKETS = ((30, '0–30 days'), (60, '31–60 days'), (90, '61–90 days'),
               (None, 'Over 90 days'))

DETAIL_COLUMNS = [
    column('reference', 'Reference', width=1.2, excel_width=20),
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('age_bucket', 'Age', width=0.9, align='center', excel_width=14),
    column('vendor', 'Vendor / Party', width=1.6, excel_width=26),
    column('item', 'Item / Scope', width=1.8, excel_width=30),
    column('ordered_qty', 'Ordered', FMT_NUMBER, width=0.9),
    column('received_qty', 'Received', FMT_NUMBER, width=0.9),
    column('open_qty', 'Open Qty', FMT_NUMBER, width=0.9,
           formula='={ordered_qty}-{received_qty}'),
    column('amount', 'Open Value', FMT_MONEY, width=1.3),
]


class ProjectCommitmentsReport(BaseProjectReport):

    REPORT_NAME = 'Open Commitments'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Open Commitments'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(
            params, default_days=window_days('project-commitments'))
        vendor = ctx.resolve_vendor(params, company)
        search = ctx.search(params)

        ordered = self._ordered_not_received(company, project, date_from, date_to,
                                             vendor, search)
        grir = self._received_not_billed(company, project, date_from, date_to,
                                         vendor, search)
        subcontract = self._open_work_orders(company, project, vendor, search)

        buckets = [(ORDERED, ordered), (GRIR, grir), (SUBCONTRACT, subcontract)]
        rows, totals = self._banded(buckets)
        grand = sum(totals.values(), ZERO)

        by_vendor = self._group([r for _, group in buckets for r in group], 'vendor')
        by_age = self._group([r for _, group in buckets for r in group], 'age_bucket')

        sections = [
            cards_section([
                card('Total Open Commitment', fmt_number(grand), color='danger'),
                card('Ordered, Not Received', fmt_number(totals[ORDERED]), color='warning'),
                card('Received, Not Billed', fmt_number(totals[GRIR]), color='info'),
                card('Open Work Orders', fmt_number(totals[SUBCONTRACT]), color='primary'),
                card('Open Lines', fmt_int(sum(len(g) for _, g in buckets)),
                     color='primary', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'vendor': vendor.supplier_name if vendor else 'All vendors',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'aged_from': 'Order / award date',
                'search': search or '—',
            }),
            breakdown_section(
                header='Commitment by Vendor',
                rows=top_n(by_vendor, 'amount', limit=12),
                columns=[
                    column('vendor', 'Vendor / Party', width=2.0, excel_width=32),
                    column('amount', 'Open Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('donut', 'vendor', 'amount', title='Commitment by Vendor'),
                share_column='amount',
                totals={'amount': 'sum'},
                empty_text='No open commitment for the selected filters.',
            ),
            breakdown_section(
                header='Commitment by Age',
                rows=self._ordered_ages(by_age),
                columns=[
                    column('age_bucket', 'Age', width=1.4, excel_width=22),
                    column('amount', 'Open Value', FMT_MONEY, width=1.4),
                ],
                chart=chart('bar', 'age_bucket', 'amount', title='Ageing'),
                totals={'amount': 'sum'},
                empty_text='No open commitment for the selected filters.',
            ),
            table_section(
                header='Open Commitments — Detail',
                columns=DETAIL_COLUMNS,
                rows=rows,
                totals={'amount': 'sum'},
                grouped=True,
                empty_text='Nothing is committed and outstanding for the selected filters.',
            ),
            note_section(
                'These are obligations, not costs — none of them appears in the Project '
                'Cost Ledger yet, which is exactly why they are worth watching: a project '
                'that looks under budget on actuals can already be over once commitments '
                'land. "Received, not billed" is the GR/IR accrual the period-end close '
                'depends on. The three bands are kept separate because they sit at '
                'different points in the chain, and a single total would hide which stage '
                'is stuck.',
                header='Commitment against cost',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — open commitments as at {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── the three kinds ─────────────────────────────────────────────────────

    @classmethod
    def _ordered_not_received(cls, company, project, date_from, date_to, vendor, search):
        lines = project_scope.purchase_order_lines(
            company, project, date_from=date_from, date_to=date_to, vendor=vendor)
        rows = []
        for line in lines:
            ordered_qty = dec(line.ordered_quantity)
            received_qty = dec(line.received_quantity)
            open_qty = ordered_qty - received_qty
            if open_qty <= ZERO:
                continue
            order = line.purchase_order
            item = line.item.name if line.item_id else '—'
            if search and search.lower() not in f'{order.po_no} {item}'.lower():
                continue
            unit_value = (dec(line.line_total) / ordered_qty) if ordered_qty else ZERO
            rows.append(cls._row(
                order.po_no, order.created_at.date() if order.created_at else None,
                order.supplier.supplier_name if order.supplier_id else '—',
                item, ordered_qty, received_qty, open_qty * unit_value))
        return rows

    @classmethod
    def _received_not_billed(cls, company, project, date_from, date_to, vendor, search):
        lines = project_scope.purchase_order_lines(
            company, project, date_from=date_from, date_to=date_to, vendor=vendor)
        rows = []
        for line in lines:
            received_qty = dec(line.received_quantity)
            billed_qty = dec(line.billed_quantity)
            open_qty = received_qty - billed_qty
            if open_qty <= ZERO:
                continue
            order = line.purchase_order
            item = line.item.name if line.item_id else '—'
            if search and search.lower() not in f'{order.po_no} {item}'.lower():
                continue
            ordered_qty = dec(line.ordered_quantity)
            unit_value = (dec(line.line_total) / ordered_qty) if ordered_qty else ZERO
            rows.append(cls._row(
                order.po_no, order.created_at.date() if order.created_at else None,
                order.supplier.supplier_name if order.supplier_id else '—',
                item, received_qty, billed_qty, open_qty * unit_value))
        return rows

    @classmethod
    def _open_work_orders(cls, company, project, vendor, search):
        orders = project_scope.work_orders(
            company, project, statuses=('draft', 'issued', 'in_progress'))
        if vendor is not None:
            orders = orders.filter(subcontractor=vendor)
        rows = []
        for order in orders:
            scope = order.scope_description or (order.package.title if order.package_id else '—')
            if search and search.lower() not in f'{order.wo_no} {scope}'.lower():
                continue
            rows.append(cls._row(
                order.wo_no, order.start_date,
                order.subcontractor.supplier_name if order.subcontractor_id else
                (order.team.name if order.team_id else '—'),
                scope, ZERO, ZERO, dec(order.value)))
        return rows

    # ── shaping ─────────────────────────────────────────────────────────────

    @classmethod
    def _row(cls, reference, when, vendor, item, ordered_qty, received_qty, amount):
        return {
            'reference': reference, 'date': when,
            'age_bucket': cls._age_bucket(when),
            'vendor': vendor, 'item': item,
            'ordered_qty': ordered_qty, 'received_qty': received_qty,
            'open_qty': ordered_qty - received_qty, 'amount': amount,
        }

    @staticmethod
    def _age_bucket(when):
        if not when:
            return 'Undated'
        days = (date.today() - when).days
        for limit, label in AGE_BUCKETS:
            if limit is None or days <= limit:
                return label
        return AGE_BUCKETS[-1][1]

    @staticmethod
    def _banded(buckets):
        rows, totals = [], {}
        for label, group in buckets:
            subtotal = sum((r['amount'] for r in group), ZERO)
            totals[label] = subtotal
            if not group:
                continue
            rows.append(group_row(label, level=0))
            rows.extend(sorted(group, key=lambda r: r['amount'], reverse=True))
            rows.append(subtotal_row(f'Total — {label}', {'amount': subtotal}, level=0))
        if rows:
            rows.append(subtotal_row('Total Open Commitment',
                                     {'amount': sum(totals.values(), ZERO)},
                                     level=0, grand=True))
        return rows, totals

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            grouped[row[key]] = grouped.get(row[key], ZERO) + row['amount']
        return [{key: label, 'amount': amount}
                for label, amount in sorted(grouped.items(), key=lambda kv: kv[1],
                                            reverse=True)]

    @staticmethod
    def _ordered_ages(rows):
        """Ageing reads oldest-last in bucket order, not by size."""
        order = [label for _, label in AGE_BUCKETS] + ['Undated']
        return sorted(rows, key=lambda r: order.index(r['age_bucket'])
                      if r['age_bucket'] in order else len(order))
