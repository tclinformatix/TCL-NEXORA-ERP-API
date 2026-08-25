"""
Wave 14, part 3 — closing the pre-cutover fiscal periods.

Wave 1 created FY2022-23 through FY2026-27 as 60 monthly periods and left them
all OPEN, because every later wave needed to post into its own history. Once the
history is in, the periods that hold it should not stay editable.

**This is not cosmetic.** Every journal-posting service in Nexora resolves its
period with ``status='OPEN'`` and fails when none is found — GRN, material issue,
stock adjustment, stock transfer, opening stock, and the reversal path in
``PostingEngine``. Closing a period genuinely stops posting into it.

Which is exactly why the boundary matters, and why this runs **last** in the
wave. The cutover month stays OPEN so the count adjustment (part 2) and the
first days of live trading can post. Everything strictly before it closes.

``CLOSED``, not ``LOCKED``: the two behave identically to the posting services
today, but ``CLOSED`` is the ordinary month-end state an accountant expects to be
able to reverse for a late adjustment. ``LOCKED`` reads as permanent and belongs
to the finance team after sign-off, not to a migration.
"""
from datetime import date

CLOSED = 'CLOSED'
OPEN = 'OPEN'


def month_start(value: date) -> date:
    return value.replace(day=1)


class FiscalPeriodCloser:
    """Closes every period ending before the cutover month."""

    def __init__(self, config, *, cutover_date=None, run=None, dry_run=False,
                 stdout=None):
        self.config = config
        self.cutover_date = cutover_date
        self.run = run
        self.dry_run = dry_run
        self._stdout = stdout
        self._issues: list[dict] = []
        self.stats = {'periods': 0, 'closed': 0, 'left_open': 0, 'already_closed': 0}

    def log(self, message):
        (self._stdout.write if self._stdout is not None else print)(message)

    # -------------------------------------------------------------------- run

    def close(self):
        from accounting.models import FiscalPeriod

        if self.cutover_date is None:
            self.log('[stock_reconciliation.periods] no --cutover-date given: '
                     'periods left as they are. Closing needs a boundary, and '
                     'guessing one would seal months the client is still using.')
            return self.stats

        boundary = month_start(self.cutover_date)
        periods = FiscalPeriod.objects.filter(
            fiscal_year__company=self.config.COMPANY).select_related('fiscal_year')
        self.stats['periods'] = periods.count()

        to_close, leave = [], []
        for period in periods:
            if period.end_date < boundary:
                (leave if period.status == CLOSED else to_close).append(period)
                if period.status == CLOSED:
                    self.stats['already_closed'] += 1
            else:
                self.stats['left_open'] += 1

        mode = 'DRY RUN' if self.dry_run else 'LIVE'
        self.log(f'[stock_reconciliation.periods] {mode}: cutover {self.cutover_date}, '
                 f'boundary {boundary} — {len(to_close)} to close, '
                 f'{self.stats["left_open"]} left open, '
                 f'{self.stats["already_closed"]} already closed')

        self._report_open_documents(boundary)

        if not to_close:
            return self.stats

        if self.dry_run:
            self.stats['closed'] = len(to_close)
            for period in sorted(to_close, key=lambda p: p.start_date)[:6]:
                self.log(f'[stock_reconciliation.periods]   would close '
                         f'{period.name} ({period.start_date} to {period.end_date})')
            if len(to_close) > 6:
                self.log(f'[stock_reconciliation.periods]   ... and '
                         f'{len(to_close) - 6} more')
            return self.stats

        # A plain update(), not save(): FiscalPeriod.save() calls full_clean(),
        # whose overlap check re-queries every sibling period — 60 periods would
        # be 60 needless validations of data wave 1 already validated, and a
        # status change cannot introduce an overlap.
        self.stats['closed'] = FiscalPeriod.objects.filter(
            pk__in=[p.pk for p in to_close]).update(status=CLOSED)
        self.log(f'[stock_reconciliation.periods]   closed {self.stats["closed"]}')
        self.flush_issues()
        return self.stats

    def _report_open_documents(self, boundary):
        """
        Anything dated after the boundary is unaffected — but wave 11 migrated 20
        future-dated goods receipts running to 2026-12-29, and it is worth saying
        out loud which still-open periods hold them rather than letting someone
        discover it when a reversal will not post.
        """
        from inventory_management.stock_management.models import InventoryStockLedger

        future = InventoryStockLedger.objects.filter(date__gte=boundary).count()
        if future:
            self.log(f'[stock_reconciliation.periods]   note: {future} stock '
                     f'ledger rows are dated on or after {boundary} and sit in '
                     f'periods that stay open')
            self._record('stock ledger rows dated after the cutover boundary '
                         'remain in open periods',
                         severity='warn', rows=future, boundary=str(boundary))

    # -------------------------------------------------------------- reporting

    def _record(self, reason, severity='warn', **detail):
        self._issues.append({
            'module': 'stock_reconciliation', 'entity': 'fiscal_periods',
            'old_pk': '-', 'severity': severity, 'reason': reason, 'detail': detail,
        })

    def flush_issues(self):
        if not self._issues or self.dry_run or self.run is None:
            self._issues.clear()
            return
        from ..models import MigrationIssue

        MigrationIssue.objects.bulk_create(
            [MigrationIssue(run=self.run, **issue) for issue in self._issues])
        self._issues.clear()
