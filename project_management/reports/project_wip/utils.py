"""
A6 — Work in Progress (WIP).

WIP is where project cost sits between being incurred and being recognised
against revenue: capitalised on the way in, relieved on the way out, with the
balance carried on the balance sheet in between.

Two views, deliberately both present:

* **Balance** (``WIPBalance``) — the standing position per cost center and item
  category. This is the number that must agree with the WIP control account.
* **Movement** (``WIPEntry``) — the entries that produced it in the period, plus
  the relief documents that discharged them.

``WIPEntry.amount_base`` is *signed* (positive capitalise, negative relieve), so
the movement table sums directly to the change in balance; the report does not
re-sign it, which is why the two views reconcile.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, BaseProjectReport, ZERO, breakdown_section,
    card, cards_section, chart, column, dec, fmt_date, fmt_int, fmt_number,
    group_row, info_section, note_section, project_scope, subtotal_row,
    table_section,
)
from ..catalogue.registry import window_days

BALANCE_COLUMNS = [
    column('project', 'Project', width=1.4, excel_width=24),
    column('cost_center', 'Cost Center', width=1.5, excel_width=24),
    column('item_category', 'Item Category', width=1.3, excel_width=22),
    column('capitalized', 'Capitalised', FMT_MONEY, width=1.3),
    column('relieved', 'Relieved', FMT_MONEY, width=1.3),
    column('balance', 'WIP Balance', FMT_MONEY, width=1.3,
           formula='={capitalized}-{relieved}'),
]

MOVEMENT_COLUMNS = [
    column('date', 'Date', FMT_DATE, width=0.9, excel_width=13),
    column('direction', 'Direction', width=1.0, align='center', excel_width=15),
    column('cost_center', 'Cost Center', width=1.4, excel_width=24),
    column('item_category', 'Item Category', width=1.2, excel_width=20),
    column('boq_item', 'BOQ Item', width=1.5, excel_width=26),
    column('voucher', 'Voucher', width=1.0, excel_width=18),
    column('status', 'Status', width=0.9, align='center', excel_width=14),
    column('amount', 'Amount (signed)', FMT_MONEY, width=1.3),
]


class ProjectWIPReport(BaseProjectReport):

    REPORT_NAME = 'Work in Progress'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'WIP'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        date_from, date_to = ctx.date_range(params, default_days=window_days('project-wip'))
        cost_center = ctx.resolve_cost_center(params, company, project)
        item_category = ctx.resolve_item_category(params, company)

        balances = project_scope.wip_balances(company, project)
        if cost_center is not None:
            balances = balances.filter(cost_center=cost_center)
        if item_category is not None:
            balances = balances.filter(item_category=item_category)
        balances = balances.order_by(
            'project__project_name', 'cost_center__cost_center_name')

        balance_rows, capitalised, relieved = self._balance_rows(balances)
        balance = capitalised - relieved

        entries = project_scope.wip_entries(company, project, date_from, date_to)
        if cost_center is not None:
            entries = entries.filter(cost_center=cost_center)
        if item_category is not None:
            entries = entries.filter(item_category=item_category)
        entries = entries.order_by('entry_date')

        movement_rows, period_movement = self._movement_rows(entries)

        reliefs = project_scope.wip_relief_documents(company, project, date_from, date_to)
        relief_total = sum((dec(r.total_amount_base) for r in reliefs), ZERO)

        by_category = self._group(balance_rows, 'item_category')
        by_centre = self._group(balance_rows, 'cost_center')

        sections = [
            cards_section([
                card('Capitalised to Date', fmt_number(capitalised), color='info',
                     excel_sum='capitalized'),
                card('Relieved to Date', fmt_number(relieved), color='warning',
                     excel_sum='relieved'),
                card('WIP Balance', fmt_number(balance), color='primary'),
                card('Movement in Period', fmt_number(period_movement), color='success'),
                card('Relief Documents', fmt_int(reliefs.count()), color='info', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'cost_center': cost_center.cost_center_name if cost_center else 'All cost centers',
                'item_category': item_category.name if item_category else 'All categories',
                'period': f'{fmt_date(date_from)} to {fmt_date(date_to)}',
                'relief_value_in_period': fmt_number(relief_total),
            }),
            breakdown_section(
                header='WIP Balance by Cost Center',
                rows=by_centre,
                columns=[
                    column('cost_center', 'Cost Center', width=1.8, excel_width=28),
                    column('capitalized', 'Capitalised', FMT_MONEY, width=1.2),
                    column('relieved', 'Relieved', FMT_MONEY, width=1.2),
                    column('balance', 'Balance', FMT_MONEY, width=1.2),
                ],
                chart=chart('stacked_bar', 'cost_center', None, title='WIP by Cost Center',
                            series=[('relieved', 'Relieved'), ('balance', 'Balance')]),
                totals={'capitalized': 'sum', 'relieved': 'sum', 'balance': 'sum'},
                empty_text='No WIP balance for the selected filters.',
            ),
            breakdown_section(
                header='WIP Balance by Item Category',
                rows=by_category,
                columns=[
                    column('item_category', 'Item Category', width=1.8, excel_width=28),
                    column('balance', 'Balance', FMT_MONEY, width=1.4),
                ],
                chart=chart('donut', 'item_category', 'balance', title='WIP Mix'),
                share_column='balance',
                totals={'balance': 'sum'},
                empty_text='No WIP balance for the selected filters.',
            ),
            # Balance first: the KPI cards bind their live Excel sums to the
            # report's *first* table section, and it is the standing balance
            # those cards report, not the period movement.
            table_section(
                header='WIP Balance — Detail',
                columns=BALANCE_COLUMNS,
                rows=balance_rows,
                totals={'capitalized': 'sum', 'relieved': 'sum', 'balance': 'sum'},
                empty_text='No WIP balance for the selected filters.',
            ),
            table_section(
                header='WIP Movement in Period',
                columns=MOVEMENT_COLUMNS,
                rows=movement_rows,
                totals={'amount': 'sum'},
                grouped=True,
                empty_text='No WIP entry in the selected period.',
            ),
            note_section(
                'The balance table is the standing position and should agree with the WIP '
                'control account in the general ledger. The movement table shows only the '
                'entries dated inside the selected period, so it explains the change in '
                'that balance rather than the balance itself. Entry amounts are signed as '
                'stored — positive capitalises into WIP, negative relieves it to cost of '
                'sales — so the movement column sums to the net change without any '
                're-signing here.',
                header='Reading the two tables together',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — balance as at {fmt_date(date_to)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _balance_rows(balances):
        rows, capitalised, relieved = [], ZERO, ZERO
        for record in balances:
            cap = dec(record.capitalized_base)
            rel = dec(record.relieved_base)
            capitalised += cap
            relieved += rel
            rows.append({
                'project': record.project.project_name if record.project_id else '—',
                'cost_center': (record.cost_center.cost_center_name
                                if record.cost_center_id else '—'),
                'item_category': (record.item_category.name
                                  if record.item_category_id else '—'),
                'capitalized': cap,
                'relieved': rel,
                'balance': cap - rel,
            })
        return rows, capitalised, relieved

    @staticmethod
    def _movement_rows(entries):
        """Banded by direction — capitalisations and reliefs read as two different
        events and interleaving them by date obscures which way WIP moved."""
        rows, total = [], ZERO
        buckets = {}
        for entry in entries:
            buckets.setdefault(entry.direction, []).append(entry)

        for direction in (project_scope.WIP_CAPITALIZE, project_scope.WIP_RELIEVE):
            bucket = buckets.get(direction)
            if not bucket:
                continue
            label = dict(bucket[0].ENTRY_DIRECTION).get(direction, direction)
            rows.append(group_row(label, level=0))
            subtotal = ZERO
            for entry in bucket:
                amount = dec(entry.amount_base)
                subtotal += amount
                rows.append({
                    'date': entry.entry_date,
                    'direction': label,
                    'cost_center': (entry.cost_center.cost_center_name
                                    if entry.cost_center_id else '—'),
                    'item_category': (entry.item_category.name
                                      if entry.item_category_id else '—'),
                    'boq_item': (entry.boq_budgeting_line.boq_item.name
                                 if entry.boq_budgeting_line_id else '—'),
                    'voucher': (entry.journal_entry.doc_no
                                if entry.journal_entry_id else '—'),
                    'status': entry.get_status_display(),
                    'amount': amount,
                })
            rows.append(subtotal_row(f'Total — {label}', {'amount': subtotal}, level=0))
            total += subtotal

        if rows:
            rows.append(subtotal_row('Net Movement', {'amount': total}, level=0, grand=True))
        return rows, total

    @staticmethod
    def _group(rows, key):
        grouped = {}
        for row in rows:
            bucket = grouped.setdefault(
                row[key], {key: row[key], 'capitalized': ZERO, 'relieved': ZERO,
                           'balance': ZERO})
            bucket['capitalized'] += row['capitalized']
            bucket['relieved'] += row['relieved']
            bucket['balance'] += row['balance']
        return sorted(grouped.values(), key=lambda r: r['balance'], reverse=True)
