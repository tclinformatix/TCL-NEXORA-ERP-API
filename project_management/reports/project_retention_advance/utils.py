"""
A7 — Retention & Advance Register.

Two amounts that sit outside the P&L but decide whether a project is cash-positive.

**Retention** is withheld from every certificate as security and released on
milestones — a receivable, not a loss. **Advances** are the reverse: money taken
(or paid) up front and recovered by deduction from later bills.

Both run on the client side (contract, via IPC) and the subcontractor side
(package, via RA bill), and the two directions must not be netted — owing a
subcontractor's retention while a client owes you yours is two exposures, not
zero. They are banded separately and the grand total is deliberately omitted.
"""

from ..base import (
    FMT_DATE, FMT_INT, FMT_MONEY, FMT_PERCENT, BaseProjectReport, ZERO,
    breakdown_section, card, cards_section, chart, column, dec, fmt_date, fmt_int,
    fmt_number, group_row, info_section, note_section, project_scope,
    subtotal_row, table_section,
)

CLIENT, SUBCONTRACTOR = 'Client (receivable)', 'Subcontractor (payable)'

RETENTION_COLUMNS = [
    column('side', 'Side', width=1.2, excel_width=20),
    column('reference', 'Contract / Package', width=1.6, excel_width=26),
    column('bill_type', 'Bill Type', width=0.8, align='center', excel_width=12),
    column('bill_ref', 'Bill Ref', width=1.1, excel_width=18),
    column('held', 'Held', FMT_MONEY, width=1.2),
    column('released', 'Released', FMT_MONEY, width=1.2),
    column('balance', 'Balance', FMT_MONEY, width=1.2, formula='={held}-{released}'),
    column('trigger', 'Release Trigger', width=1.1, excel_width=18),
    column('released_at', 'Released On', FMT_DATE, width=0.9, excel_width=13),
]

ADVANCE_COLUMNS = [
    column('side', 'Side', width=1.2, excel_width=20),
    column('reference', 'Contract / Package', width=1.6, excel_width=26),
    column('advance_type', 'Type', width=1.1, excel_width=18),
    column('paid_date', 'Paid On', FMT_DATE, width=0.9, excel_width=13),
    column('advance_amount', 'Advance', FMT_MONEY, width=1.2),
    column('recovered', 'Recovered', FMT_MONEY, width=1.2),
    column('balance', 'Outstanding', FMT_MONEY, width=1.2),
    column('recovery_pct', 'Recovery %', FMT_PERCENT, width=0.9),
    column('status', 'Status', width=1.0, align='center', excel_width=16),
]


class ProjectRetentionAdvanceReport(BaseProjectReport):

    REPORT_NAME = 'Retention & Advance Register'
    IS_LANDSCAPE = True
    SHEET_TITLE = 'Retention & Advances'

    def build(self, params):
        ctx = self.ctx
        company = ctx.resolve_company(params)
        project = ctx.resolve_project(params, company)
        contract = ctx.resolve_contract(params, company, project)
        as_of = ctx.as_of(params)

        retention = project_scope.retention_ledger(company, project)
        if contract is not None:
            retention = retention.filter(contract=contract)
        retention = retention.order_by('contract__contract_no', 'bill_ref')

        advances = project_scope.advances(company, project)
        if contract is not None:
            advances = advances.filter(contract=contract)
        advances = advances.order_by('contract__contract_no', 'paid_date')
        recoveries = self._recovered_by_advance(project_scope.advance_recoveries(
            company, project))

        retention_rows, retention_totals = self._retention_rows(retention)
        advance_rows, advance_totals = self._advance_rows(advances, recoveries)

        sections = [
            cards_section([
                card('Retention Held (client)', fmt_number(
                    retention_totals[CLIENT]['held']), color='info'),
                card('Retention Receivable', fmt_number(
                    retention_totals[CLIENT]['balance']), color='primary'),
                card('Retention Payable', fmt_number(
                    retention_totals[SUBCONTRACTOR]['balance']), color='warning'),
                card('Advances Outstanding', fmt_number(
                    advance_totals[CLIENT]['balance']
                    + advance_totals[SUBCONTRACTOR]['balance']), color='danger'),
                card('Advance Records', fmt_int(advances.count()), color='info', fmt=FMT_INT),
            ]),
            info_section({
                'company': company.company_name,
                'project': (f'{project.project_name} ({project.project_code})'
                            if project else 'All projects'),
                'contract': contract.contract_no if contract else 'All contracts',
                'as_at': fmt_date(as_of),
                'retention_records': fmt_int(retention.count()),
            }),
            breakdown_section(
                header='Retention by Side',
                rows=[{'side': side, **totals}
                      for side, totals in retention_totals.items()],
                columns=[
                    column('side', 'Side', width=1.6, excel_width=26),
                    column('held', 'Held', FMT_MONEY, width=1.2),
                    column('released', 'Released', FMT_MONEY, width=1.2),
                    column('balance', 'Balance', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'side', None, title='Retention Position',
                            series=[('released', 'Released'), ('balance', 'Still Held')]),
                empty_text='No retention recorded.',
            ),
            breakdown_section(
                header='Advances by Side',
                rows=[{'side': side, **totals} for side, totals in advance_totals.items()],
                columns=[
                    column('side', 'Side', width=1.6, excel_width=26),
                    column('advance_amount', 'Advanced', FMT_MONEY, width=1.2),
                    column('recovered', 'Recovered', FMT_MONEY, width=1.2),
                    column('balance', 'Outstanding', FMT_MONEY, width=1.2),
                ],
                chart=chart('grouped_bar', 'side', None, title='Advance Recovery',
                            series=[('recovered', 'Recovered'), ('balance', 'Outstanding')]),
                empty_text='No advance recorded.',
            ),
            table_section(
                header='Retention Ledger',
                columns=RETENTION_COLUMNS,
                rows=retention_rows,
                totals={'held': 'sum', 'released': 'sum', 'balance': 'sum'},
                grouped=True,
                empty_text='No retention recorded for the selected filters.',
            ),
            table_section(
                header='Advance Register',
                columns=ADVANCE_COLUMNS,
                rows=advance_rows,
                totals={'advance_amount': 'sum', 'recovered': 'sum', 'balance': 'sum'},
                grouped=True,
                empty_text='No advance recorded for the selected filters.',
            ),
            note_section(
                'Client-side and subcontractor-side balances are shown separately and are '
                'never netted: retention a client still owes you and retention you still '
                'owe a subcontractor are two distinct exposures, and a single net figure '
                'would hide both. Retention is a receivable pending its release trigger, '
                'not a cost. Advance "recovered" is the sum of the recovery schedule '
                'actually applied to bills, which can lag the outstanding balance the '
                'advance record itself carries.',
                header='Why the two sides are not netted',
            ),
        ]

        scope = project.project_name if project else 'All projects'
        return {
            'company': company,
            'sub_title': f'{scope} — as at {fmt_date(as_of)}',
            'sections': sections,
        }

    # ── helpers ─────────────────────────────────────────────────────────────

    @staticmethod
    def _side(record):
        """A row belongs to the client side when it hangs off a contract, and to
        the subcontractor side when it hangs off a package."""
        return CLIENT if record.contract_id else SUBCONTRACTOR

    @staticmethod
    def _reference(record):
        if record.contract_id:
            return record.contract.contract_no
        if record.package_id:
            return record.package.package_no
        return '—'

    @classmethod
    def _retention_rows(cls, retention):
        buckets = {CLIENT: [], SUBCONTRACTOR: []}
        totals = {side: {'held': ZERO, 'released': ZERO, 'balance': ZERO}
                  for side in buckets}
        for record in retention:
            side = cls._side(record)
            held, released = dec(record.held_amount), dec(record.released_amount)
            balance = dec(record.balance)
            totals[side]['held'] += held
            totals[side]['released'] += released
            totals[side]['balance'] += balance
            buckets[side].append({
                'side': side,
                'reference': cls._reference(record),
                'bill_type': record.bill_type or '—',
                'bill_ref': record.bill_ref or '—',
                'held': held,
                'released': released,
                'balance': balance,
                'trigger': record.release_trigger or '—',
                'released_at': record.released_at,
            })
        return cls._banded(buckets, totals, ('held', 'released', 'balance')), totals

    @classmethod
    def _advance_rows(cls, advances, recoveries):
        buckets = {CLIENT: [], SUBCONTRACTOR: []}
        totals = {side: {'advance_amount': ZERO, 'recovered': ZERO, 'balance': ZERO}
                  for side in buckets}
        for record in advances:
            side = cls._side(record)
            amount = dec(record.advance_amount)
            recovered = recoveries.get(record.pk, ZERO)
            balance = dec(record.balance)
            totals[side]['advance_amount'] += amount
            totals[side]['recovered'] += recovered
            totals[side]['balance'] += balance
            buckets[side].append({
                'side': side,
                'reference': cls._reference(record),
                'advance_type': record.get_advance_type_display(),
                'paid_date': record.paid_date,
                'advance_amount': amount,
                'recovered': recovered,
                'balance': balance,
                'recovery_pct': dec(record.recovery_pct),
                'status': record.get_status_display(),
            })
        return cls._banded(buckets, totals,
                           ('advance_amount', 'recovered', 'balance')), totals

    @staticmethod
    def _banded(buckets, totals, keys):
        """One band per side, each closing with its own subtotal. No grand total —
        summing a receivable and a payable would be meaningless."""
        rows = []
        for side, entries in buckets.items():
            if not entries:
                continue
            rows.append(group_row(side, level=0))
            rows.extend(entries)
            rows.append(subtotal_row(
                f'Total — {side}', {key: totals[side][key] for key in keys}, level=0))
        return rows

    @staticmethod
    def _recovered_by_advance(recoveries):
        totals = {}
        for recovery in recoveries:
            totals[recovery.advance_id] = (totals.get(recovery.advance_id, ZERO)
                                           + dec(recovery.recovery_amount))
        return totals
