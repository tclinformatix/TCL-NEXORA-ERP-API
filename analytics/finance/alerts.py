"""
Derived risk signals: eleven questions asked of data that already exists.

## No new models, and no new truth

Every signal here reads something another part of the system already maintains
and states a fact about it. Nothing is stored, nothing is scored, and there is
no threshold that pretends to be a policy -- the one number that looks like a
policy (`CONCENTRATION_THRESHOLD`) is documented as "the point past which most
of it is in one place is a true sentence", not as a risk limit.

## One failing signal must not take the panel with it

Each signal is a method returning a group or `None`, and each is called through
`_collect`, which catches everything. A signal that raises is reported by name
in `not_computed` and the other ten still render. The alternative -- one
`AttributeError` in the reconciliation query blanking the whole risk panel --
is how a page that exists to surface problems becomes the problem.

## Signals are permission-gated individually

The widget is gated on `accounting-reports:view`, but three of its signals read
treasury and reconciliation data that carry their own features. Somebody who may
run a trial balance is not automatically somebody who may learn that the company
is nine days from a negative bank balance. Those signals check
`context.has(...)` and are simply absent otherwise -- absent, not "denied",
because a reader cannot act on an alert they are not allowed to see.
"""
import logging
from datetime import timedelta

from django.db.models import Count, Q, Sum

from accounting.models import FiscalPeriod, JournalEntry
from accounting.reports.base.domain import (
    ASSET_TYPES,
    BALANCE_SHEET_TYPES,
    EQUITY_TYPES,
    EXPENSE_TYPES,
    LIABILITY_TYPES,
    PROFIT_LOSS_TYPES,
    REVENUE_TYPES,
)
from accounting.reports.voucher_sequence_audit.utils import VoucherSequenceAuditReport

from analytics.core import periods
from analytics.core.cache import (
    DOMAIN_BUDGET,
    DOMAIN_CASH,
    DOMAIN_CONFIG,
    DOMAIN_LEDGER,
    DOMAIN_PAYABLES,
    DOMAIN_RECONCILIATION,
    TTL_TODAY,
)
from analytics.core.money import ZERO, money, present, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import (
    FEATURE_BANK_RECONCILIATION,
    FEATURE_CASH_MANAGEMENT,
    POSTED_STATUSES,
    TOP_N,
    FinanceProvider,
)
from .liquidity import CONCENTRATION_THRESHOLD

logger = logging.getLogger(__name__)

CRITICAL = 'critical'
WARNING = 'warning'
INFO = 'info'

SEVERITY_ORDER = {CRITICAL: 0, WARNING: 1, INFO: 2}

#: A ledger out by less than a cent is rounding, not a defect.
BALANCE_TOLERANCE = to_decimal('0.01')

#: Reversals above this multiple of the previous period's count are worth a
#: look. Not a fraud threshold -- a doubling is simply unusual enough to name.
REVERSAL_MULTIPLE = 2

#: Below this many reversals the multiple is noise: one reversal last period and
#: three this period is a 3x "spike" that means nothing.
REVERSAL_FLOOR = 5

#: Voucher backlog buckets, in days since the voucher date.
BACKLOG_BUCKETS = ((30, 'over 30 days old'), (90, 'over 90 days old'))

#: Every signal, by method name without its leading underscore, in the order
#: they are run. Order does not decide presentation -- the groups are sorted by
#: severity afterwards -- but it does decide which one populates the shared
#: payables report first.
SIGNALS = (
    'ledger_out_of_balance',
    'negative_cash_forecast',
    'voucher_backlog',
    'ap_overdue',
    'gr_ir_open',
    'voucher_number_gaps',
    'reversal_spike',
    'unreconciled_bank',
    'open_period_past_end',
    'cash_concentration',
    'missing_configuration',
)


@register
class AlertsProvider(FinanceProvider):
    """`finance.alerts` -- everything on this page that wants somebody's attention."""

    key = 'finance.alerts'
    widget = 'finance.alerts'
    cache_domains = (DOMAIN_LEDGER, DOMAIN_CASH, DOMAIN_PAYABLES,
                     DOMAIN_RECONCILIATION, DOMAIN_BUDGET, DOMAIN_CONFIG)
    # Short: this is the panel a reader refreshes when they have just fixed
    # something, and a fifteen-minute-old "still broken" is worse than a query.
    cache_ttl = TTL_TODAY

    # First ERP slice exposed to the AI assistant (ai_access/): a risk-alerts
    # summary is the ERP twin of HRM's first slice, `hr.attendance_summary` --
    # foundational, and already list-shaped around `groups`. Absent signals
    # (permission-gated per-signal, see the module docstring) are simply
    # missing from `groups`, exactly as they are for a human reading this tab,
    # so nothing here widens what the caller could already see.
    ai_summary = (
        'Every open risk signal on the Finance & Accounting tab -- unposted '
        'backlog, overdue payables, reconciliation gaps, cash and budget '
        'concerns -- ranked most severe first.'
    )
    ai_metrics = (
        AIMetric('total', unit='count', definition_key='finance.alerts.total'),
        AIMetric('group_count', unit='count'),
        AIMetric('by_severity', unit='count_by_severity'),
    )
    ai_list_field = 'groups'

    def build(self):
        refusal = self.guard(groups=[], total=0, by_severity={})
        if refusal is not None:
            return refusal

        groups, not_computed = self._collect(SIGNALS)
        groups.sort(key=lambda group: (SEVERITY_ORDER.get(group['severity'], 3),
                                       -group['count']))

        by_severity = {}
        for group in groups:
            by_severity[group['severity']] = by_severity.get(group['severity'], 0) + 1

        return self.ok(
            as_of=self.context.as_of.isoformat() if self.context.as_of else None,
            window=self.window_block(),
            total=sum(group['count'] for group in groups),
            group_count=len(groups),
            by_severity=by_severity,
            groups=groups,
            # Named, not swallowed: a reader who knows the reconciliation signal
            # did not run knows not to read its silence as "all reconciled".
            not_computed=not_computed,
            basis=(
                'Derived from data other parts of the system already maintain. '
                'Nothing here is stored or scored; each finding states a fact and '
                'links to the place it can be fixed.'
            ),
        )

    # ------------------------------------------------------------------
    # plumbing

    def _collect(self, names):
        """
        Run every signal, keeping the failures apart from the findings.

        Signals are named by string and resolved with `getattr`, rather than
        held as bound methods, so that NOTHING outside the `try` touches the
        callable. Reading `signal.__name__` to build the failure report was
        itself an unguarded attribute access, and it took the whole panel down
        the first time something replaced a method with an object that had no
        `__name__` -- a panel that exists to survive one broken check.
        """
        groups, not_computed = [], []
        for name in names:
            try:
                group = getattr(self, f'_{name}')()
            except Exception:  # pragma: no cover - defensive by design
                logger.exception('Finance alert signal %s failed', name)
                not_computed.append({
                    'key': name,
                    'reason': 'This check could not be run against the current data.',
                })
                continue
            if group is not None and group.get('count'):
                groups.append(group)
        return groups, not_computed

    @staticmethod
    def _group(key, label, severity, count, why, rows=None, action=None, **extra):
        """
        One finding.

        `action` is a semantic route hint -- `{'route': 'vouchers', 'params': …}`
        -- not a URL. The frontend owns the route table (`financeLinks.js`),
        every parameter in it was read off the destination page, and emitting
        paths from here would put that table in two services.
        """
        return {
            'key': key,
            'label': label,
            'severity': severity,
            'count': count,
            'why': why,
            'action': action,
            'rows': rows or [],
            **extra,
        }

    def _entries(self):
        """Every voucher for this company up to the end of the window."""
        _, date_to = self.window()
        return JournalEntry.objects.filter(
            company_id=self.company_id, date__lte=date_to)

    # ------------------------------------------------------------------
    # 1. the identity

    def _ledger_out_of_balance(self):
        """
        Assets against liabilities, equity and the unclosed result.

        The result term is not optional. A live ledger has not closed income and
        expenditure into equity, so `assets - liabilities - equity` on this
        company reports a two-billion "difference" that is simply the year's
        trading. See `FinanceService._position`.
        """
        as_of = self.context.as_of
        rows = (self.gl().base_lines()
                .filter(account__account_type__in=BALANCE_SHEET_TYPES + PROFIT_LOSS_TYPES,
                        **({'entry__date__lte': as_of} if as_of else {}))
                .values('account__account_type')
                .annotate(debit=Sum('debit'), credit=Sum('credit')))

        assets = liabilities = equity = result = ZERO
        for row in rows:
            account_type = row['account__account_type']
            shown = present(account_type,
                            to_decimal(row['debit']) - to_decimal(row['credit']))
            if account_type in ASSET_TYPES:
                assets += shown
            elif account_type in LIABILITY_TYPES:
                liabilities += shown
            elif account_type in EQUITY_TYPES:
                equity += shown
            elif account_type in REVENUE_TYPES:
                result += shown
            elif account_type in EXPENSE_TYPES:
                result -= shown

        difference = assets - (liabilities + equity + result)
        if abs(difference) < BALANCE_TOLERANCE:
            return None

        return self._group(
            'ledger_out_of_balance',
            'The ledger does not balance',
            CRITICAL,
            1,
            'Assets do not equal liabilities plus equity plus the result to date. '
            'Every figure on this page is derived from the same lines, so all of '
            'them are suspect until this is explained.',
            rows=[{
                'id': 'identity',
                'title': f'Out by {money(difference)}',
                'subtitle': f'Assets {money(assets)} against funding '
                            f'{money(liabilities + equity + result)}',
                'note': 'Assets = Liabilities + Equity + result to date.',
            }],
            action={'route': 'reports'},
            difference=money(difference),
        )

    # ------------------------------------------------------------------
    # 2. cash runs out

    def _negative_cash_forecast(self):
        """The first day the latest generated forecast goes below zero."""
        if not self.context.has(FEATURE_CASH_MANAGEMENT, 'view'):
            return None

        from accounting.cash_forecasting.models import CashForecast

        forecast = (CashForecast.objects
                    .filter(company_id=self.company_id)
                    .order_by('-generated_at')
                    .first())
        if forecast is None:
            return None

        running = to_decimal(forecast.opening_balance)
        by_date = {}
        for line in forecast.lines.all():
            movement = to_decimal(line.inflow) - to_decimal(line.outflow)
            by_date[line.bucket_date] = by_date.get(line.bucket_date, ZERO) + movement

        first_negative, lowest, lowest_on = None, running, None
        for bucket_date in sorted(by_date):
            running += by_date[bucket_date]
            if running < lowest:
                lowest, lowest_on = running, bucket_date
            if running < 0 and first_negative is None:
                first_negative = bucket_date

        if first_negative is None:
            return None

        as_of = self.context.as_of
        days = (first_negative - as_of).days if as_of else None
        return self._group(
            'cash_goes_negative',
            'The cash forecast goes negative',
            CRITICAL,
            1,
            'The most recent generated forecast projects the balance below zero. '
            'A projection is not a fact, but this one is built from committed '
            'inflows and outflows the system already knows about.',
            rows=[{
                'id': str(forecast.id),
                'title': f'Negative from {first_negative.isoformat()}',
                'subtitle': (f'{days} days away' if days is not None else ''),
                'note': f'Low point {money(lowest)}'
                        + (f' on {lowest_on.isoformat()}' if lowest_on else ''),
            }],
            action={'route': 'cash'},
            first_negative_date=first_negative.isoformat(),
            runway_days=days,
        )

    # ------------------------------------------------------------------
    # 3. unposted work

    def _voucher_backlog(self):
        """
        Vouchers that are neither posted nor finished with, bucketed by age.

        This is the signal that matters most often, and it is invisible
        everywhere else: an unposted voucher carries no balance, so every figure
        on this page silently excludes it.
        """
        _, date_to = self.window()
        # POSTED_STATUSES, not `self.statuses`: the backlog is "what is not in
        # the balances", and that is true whether or not the reader has turned
        # `include_unposted` on. Reading `self.statuses` here would empty the
        # backlog exactly when somebody switched the toggle to look at it.
        unposted = (self._entries()
                    .exclude(status__in=POSTED_STATUSES)
                    .exclude(status__in=('ARCHIVED', 'CANCELLED', 'REVERSED')))

        total = unposted.count()
        if not total:
            return None

        ageing = []
        for days, label in BACKLOG_BUCKETS:
            cutoff = date_to - timedelta(days=days)
            count = unposted.filter(date__lt=cutoff).count()
            if count:
                ageing.append({'days': days, 'label': label, 'count': count})

        rows = [{
            'id': str(entry['id']),
            'title': entry['doc_no'] or str(entry['id']),
            'subtitle': entry['date'].isoformat() if entry['date'] else '',
            'note': (entry['narration'] or '')[:120],
            'status': entry['status'],
        } for entry in unposted.order_by('date').values(
            'id', 'doc_no', 'date', 'narration', 'status')[:TOP_N]]

        oldest = ageing[-1]['count'] if ageing else 0
        return self._group(
            'voucher_backlog',
            'Vouchers waiting to be posted',
            WARNING if oldest else INFO,
            total,
            'Not posted, so no figure on this page includes them. They move no '
            'balance until somebody posts them, and a month-end that will not '
            'reconcile usually starts here.',
            rows=rows,
            action={'route': 'vouchers'},
            ageing=ageing,
            by_status=[{
                'status': row['status'],
                'label': f"In {row['status'].title()}",
                'count': row['total'],
            } for row in unposted.values('status').annotate(total=Count('id'))
                .order_by('-total')],
        )

    # ------------------------------------------------------------------
    # 4 & 5. payables

    def _ap_report(self):
        """The payables report, computed at most once per build."""
        if not hasattr(self, '_ap_cache'):
            from snapshot.models import CompanyModelSnapShot

            from .payables import _ScopedPayables

            company = CompanyModelSnapShot.objects.filter(pk=self.company_id).first()
            self._ap_cache = (
                _ScopedPayables(self.context.request, company)
                .ap_aging(as_of=self.context.as_of)
                if company is not None else None
            )
        return self._ap_cache

    def _ap_overdue(self):
        report = self._ap_report()
        if not report:
            return None

        totals = report['totals']['invoiced_ap']
        overdue = to_decimal(totals.get('90_plus'))
        if overdue <= ZERO:
            return None

        rows = sorted(
            (row for row in report['rows']
             if to_decimal(row['invoiced_ap'].get('90_plus')) > ZERO),
            key=lambda row: -to_decimal(row['invoiced_ap']['90_plus']),
        )[:TOP_N]

        return self._group(
            'ap_over_90',
            'Payables outstanding over 90 days',
            WARNING,
            len(rows),
            'Invoiced and unpaid for more than a quarter, aged from the supplier '
            'invoice date rather than the due date -- so a supplier on long terms '
            'may appear here while still within them.',
            rows=[{
                'id': row['supplier_id'],
                'title': row['supplier_name'] or 'Unnamed supplier',
                'subtitle': money(row['invoiced_ap']['90_plus']),
                'note': f"Total invoiced {money(row['invoiced_ap_total'])}",
            } for row in rows],
            action={'route': 'payments'},
            amount=money(overdue),
        )

    def _gr_ir_open(self):
        report = self._ap_report()
        if not report:
            return None

        outstanding = to_decimal(report['totals']['gr_ir_total'])
        if outstanding <= ZERO:
            return None

        rows = sorted(
            (row for row in report['rows']
             if to_decimal(row['gr_ir_total']) > ZERO),
            key=lambda row: -to_decimal(row['gr_ir_total']),
        )[:TOP_N]

        return self._group(
            'gr_ir_open',
            'Goods received, not yet invoiced',
            WARNING,
            len(rows),
            'Value sitting in the GR-IR clearing account. It is a real liability '
            'the supplier has not billed for yet, and it clears when they do -- '
            'an old balance here usually means a missing invoice, not a dispute.',
            rows=[{
                'id': row['supplier_id'],
                'title': row['supplier_name'] or 'Unnamed supplier',
                'subtitle': money(row['gr_ir_total']),
                'note': 'Received against a purchase order, not yet billed.',
            } for row in rows],
            action={'route': 'reports'},
            amount=money(outstanding),
        )

    # ------------------------------------------------------------------
    # 6. numbering

    def _voucher_number_gaps(self):
        """
        Holes in a voucher-number run, using the audit report's own algorithm.

        `_audit` is a static method taking `[(journal_name, doc_no)]`, so it can
        be reused without the report machinery around it. Every status is
        included deliberately: a number consumed by a draft is not a gap, and
        excluding drafts would produce a page of false alarms.
        """
        date_from, date_to = self.window()
        issued = list(JournalEntry.objects
                      .filter(company_id=self.company_id,
                              date__gte=date_from, date__lte=date_to)
                      .values_list('journal__name', 'doc_no'))
        if not issued:
            return None

        findings, totals = VoucherSequenceAuditReport._audit(issued)
        count = totals['gaps'] + totals['duplicates'] + totals['unnumbered']
        if not count:
            return None

        detail = [row for row in findings if row.get('finding')][:TOP_N]
        return self._group(
            'voucher_numbering',
            'Gaps in the voucher numbering',
            # A duplicate should be impossible; a gap usually is not sinister.
            CRITICAL if totals['duplicates'] else WARNING,
            count,
            'Numbers are issued densely, so a gap means one was allocated and its '
            'voucher never saved -- usually a rolled-back transaction. A '
            'duplicate should be impossible and is worth escalating.',
            rows=[{
                'id': row['sequence'],
                'title': row['sequence'],
                'subtitle': row['finding'],
                'note': row['detail'],
            } for row in detail],
            action={'route': 'vouchers'},
            gaps=totals['gaps'],
            duplicates=totals['duplicates'],
            unnumbered=totals['unnumbered'],
        )

    # ------------------------------------------------------------------
    # 7. reversals

    def _reversal_spike(self):
        """Reversals this window against the window immediately before it."""
        date_from, date_to = self.window()
        previous_from, previous_to = periods.previous_range(date_from, date_to)

        counts = JournalEntry.objects.filter(
            company_id=self.company_id, status='REVERSED',
        ).aggregate(
            current=Count('id', filter=Q(date__gte=date_from, date__lte=date_to)),
            previous=Count('id', filter=Q(date__gte=previous_from,
                                          date__lte=previous_to)),
        )
        current, previous = counts['current'] or 0, counts['previous'] or 0

        if current < REVERSAL_FLOOR:
            return None
        if previous and current < previous * REVERSAL_MULTIPLE:
            return None
        if not previous and current < REVERSAL_FLOOR:
            return None

        return self._group(
            'reversal_spike',
            'More reversals than usual',
            WARNING,
            current,
            f'{current} vouchers were reversed this period against {previous} in '
            f'the {periods.range_description(previous_from, previous_to)} before '
            f'it. Reversal is a legitimate correction; a jump in how often it is '
            f'needed usually points at a process upstream.',
            rows=[{
                'id': str(entry['id']),
                'title': entry['doc_no'] or str(entry['id']),
                'subtitle': entry['date'].isoformat() if entry['date'] else '',
                'note': (entry['narration'] or '')[:120],
            } for entry in JournalEntry.objects.filter(
                company_id=self.company_id, status='REVERSED',
                date__gte=date_from, date__lte=date_to,
            ).order_by('-date').values('id', 'doc_no', 'date', 'narration')[:TOP_N]],
            action={'route': 'vouchers'},
            previous_count=previous,
        )

    # ------------------------------------------------------------------
    # 8. reconciliation

    def _unreconciled_bank(self):
        """Statement lines nobody has matched, and reconciliations left open."""
        if not self.context.has(FEATURE_BANK_RECONCILIATION, 'view'):
            return None

        from accounting.bank_reconciliation.models import (
            BankStatementLine,
            LineMatchStatus,
            Reconciliation,
            ReconciliationStatus,
        )

        unmatched = (BankStatementLine.objects
                     .filter(statement__company_id=self.company_id)
                     .exclude(match_status__in=(LineMatchStatus.MATCHED,
                                                LineMatchStatus.IGNORED)))
        unmatched_count = unmatched.count()

        open_recs = Reconciliation.objects.filter(
            company_id=self.company_id,
        ).exclude(status__in=(ReconciliationStatus.MATCHED,
                              ReconciliationStatus.CLOSED))
        open_count = open_recs.count()

        if not unmatched_count and not open_count:
            return None

        rows = [{
            'id': str(row['statement__bank_account_id']),
            'title': row['statement__bank_account__account_number'] or 'Bank account',
            'subtitle': f"{row['total']} unmatched line(s)",
            'note': 'Imported from a statement with nothing in the ledger to '
                    'match it to.',
        } for row in unmatched.values(
            'statement__bank_account_id',
            'statement__bank_account__account_number',
        ).annotate(total=Count('id')).order_by('-total')[:TOP_N]]

        return self._group(
            'bank_unreconciled',
            'Bank statement lines not matched',
            WARNING,
            unmatched_count or open_count,
            'A statement line with no ledger match is either a transaction that '
            'was never recorded or one recorded differently. Until it is matched, '
            'the bank balance and the GL balance answer different questions.',
            rows=rows,
            action={'route': 'reconciliation'},
            open_reconciliations=open_count,
        )

    # ------------------------------------------------------------------
    # 9. periods

    def _open_period_past_end(self):
        """Fiscal periods still OPEN after their own end date."""
        as_of = self.context.as_of
        if as_of is None:
            return None

        overdue = list(FiscalPeriod.objects.filter(
            fiscal_year__company_id=self.company_id,
            status='OPEN', end_date__lt=as_of,
        ).select_related('fiscal_year').order_by('end_date')[:TOP_N + 1])

        if not overdue:
            return None

        return self._group(
            'period_open_past_end',
            'Fiscal periods still open past their end date',
            WARNING,
            len(overdue),
            'An open period accepts postings, so a figure reported for it can '
            'still change after it has been reported. Closing a period is what '
            'makes last month final.',
            rows=[{
                'id': str(period.id),
                'title': period.name,
                'subtitle': f'Ended {period.end_date.isoformat()}',
                'note': f'{(as_of - period.end_date).days} days ago',
            } for period in overdue[:TOP_N]],
            # `fiscalperiod` is a key out of the configuration page's own
            # `STEPS` table, not a guess -- an unknown step leaves the wizard on
            # its first page and looks like a dead link.
            action={'route': 'config', 'params': {'step': 'fiscalperiod'}},
        )

    # ------------------------------------------------------------------
    # 10. concentration

    def _cash_concentration(self):
        """One bank account holding most of the available cash."""
        if not self.context.has(FEATURE_CASH_MANAGEMENT, 'view'):
            return None

        from accounting.cash_management.utils.cash_position_service import (
            CashPositionService,
        )
        from snapshot.models import CompanyModelSnapShot

        company = CompanyModelSnapShot.objects.filter(pk=self.company_id).first()
        if company is None:
            return None

        position = CashPositionService().company_position(
            company, as_of=self.context.as_of)
        available = to_decimal(position['totals']['available'])
        if available <= ZERO:
            return None

        accounts = sorted(position['accounts'],
                          key=lambda row: to_decimal(row['available']),
                          reverse=True)
        if len(accounts) < 2:
            return None

        top = accounts[0]
        share = ratio(to_decimal(top['available']), available)
        if share is None or share < CONCENTRATION_THRESHOLD:
            return None

        return self._group(
            'cash_concentration',
            'Most of the cash is in one account',
            INFO,
            1,
            f'{share:.0f}% of available cash sits in a single bank account. That '
            f'is not a problem by itself -- it is worth knowing before it becomes '
            f'one, and this page cannot know your treasury policy.',
            rows=[{
                'id': str(top['bank_account']),
                'title': top['account_number'],
                'subtitle': money(top['available']),
                'note': f'{share:.0f}% of {money(available)} available',
            }],
            action={'route': 'cash'},
            share=share,
        )

    # ------------------------------------------------------------------
    # 11. setup

    def _missing_configuration(self):
        """
        Setup the ledger needs and has not been given.

        Each of these silently degrades something: no AR control means the
        receivables tile can never show a figure; no payroll config means a
        payroll run cannot post; no asset GL config means depreciation cannot.
        None of them is an error today, which is exactly why nothing surfaces
        them until the day somebody needs them.
        """
        from accounting.asset_management.models import AssetCategoryGLConfig
        from accounting.bank_management.models import TreasuryAccountingConfig
        from accounting.payroll_accounting.models import PayrollAccountingConfig

        missing = []

        if not TreasuryAccountingConfig.objects.filter(
                company_id=self.company_id,
                default_ar_control__isnull=False).exists():
            missing.append({
                'id': 'ar_control',
                'title': 'No AR control account',
                'subtitle': 'Receivables cannot be read',
                'note': 'TreasuryAccountingConfig.default_ar_control is not set, '
                        'so the ledger has no account to read receivables from.',
            })

        if not PayrollAccountingConfig.objects.filter(
                company_id=self.company_id).exists():
            missing.append({
                'id': 'payroll_config',
                'title': 'No payroll accounting configuration',
                'subtitle': 'Payroll cannot post to the ledger',
                'note': 'An approved payroll run will fail at posting until the '
                        'expense, liability and payment accounts are mapped.',
            })

        if not AssetCategoryGLConfig.objects.filter(
                category__company_id=self.company_id).exists():
            missing.append({
                'id': 'asset_gl_config',
                'title': 'No asset category is mapped to GL accounts',
                'subtitle': 'Depreciation cannot post',
                'note': 'Depreciation resolves its accounts from the category\'s '
                        'GL config, and no category here has one.',
            })

        if not missing:
            return None

        return self._group(
            'missing_configuration',
            'Setup the ledger is waiting on',
            INFO,
            len(missing),
            'None of these is breaking anything today. Each one breaks something '
            'on the day it is first needed, which is usually the worst day to '
            'discover it.',
            rows=missing,
            action={'route': 'config', 'params': {'step': 'module-gl'}},
        )
