"""
Liquidity: what cash there is, where it sits, and when it runs out.

Two widgets. `finance.cash_position` is a fact about today, read from the
ledger. `finance.cash_forecast` is a projection somebody generated, read back
as they left it.

## Outstanding cheques are reported but never deducted

`CashPositionService` owns this rule and the reason is worth repeating because
it looks like an omission: under the direct method, issuing an outgoing cheque
already credits the bank GL account, so uncleared cheques are ALREADY out of
the GL balance. Subtracting them again would double-count them. The figure is
carried as a bank-reconciliation memo and `available` is `gl_balance -
restricted`, nothing else.

## The forecast is read, never generated

`POST /api/accounting/cash-forecast/generate/` materialises `CashForecastLine`
rows and is a write. A dashboard widget that generated a forecast in order to
display one would write to the database on every page load, and two readers
refreshing would race. This reads the most recent forecast for the company and
says how old it is; when there is none it says so rather than showing a flat
zero line, which would read as "no cash movement expected".
"""
from datetime import date

from django.db.models import Sum

from accounting.bank_management.models import BankAccount
from accounting.cash_forecasting.models import CashForecast
from accounting.cash_management.utils.cash_position_service import CashPositionService

from analytics.core.cache import DOMAIN_CASH, DOMAIN_CONFIG, TTL_LIVE, TTL_TODAY
from analytics.core.money import ZERO, money, ratio, to_decimal
from analytics.core.provider import AIMetric, register

from .base import FEATURE_CASH_MANAGEMENT, FinanceProvider

#: A single account holding more than this share of available cash is worth
#: naming. Not a rule about risk -- a threshold this page cannot know -- just
#: the point past which "most of it is in one place" is true and worth saying.
CONCENTRATION_THRESHOLD = 70.0


class LiquidityProvider(FinanceProvider):
    """Cash widgets are gated on `cash-management`, not on the report feature."""

    requires = ((FEATURE_CASH_MANAGEMENT, 'view'),)
    cache_domains = (DOMAIN_CASH, DOMAIN_CONFIG)
    cache_ttl = TTL_TODAY

    def _company(self):
        """
        The company SNAPSHOT row, not its id.

        `CashPositionService` and the forecast models both take the model
        instance, and `CompanyModelSnapShot` is ERP's company. Resolved here
        once so neither widget below does it inline.
        """
        from snapshot.models import CompanyModelSnapShot

        return CompanyModelSnapShot.objects.filter(pk=self.company_id).first()


@register
class CashPositionProvider(LiquidityProvider):
    """`finance.cash_position` -- GL, restricted and available, per bank account."""

    key = 'finance.cash_position'
    widget = 'finance.cash_position'

    ai_summary = (
        'Cash position by bank account, as at now: GL balance, restricted '
        'cash and what is actually available.'
    )
    # Names are chosen for what they mean, not the literal `totals.*` path
    # they come from -- `total`/`available` collide with other datasets'
    # vocabulary and `totals` itself is not a top-level key.
    ai_metrics = (
        AIMetric('gl_balance', unit='amount', definition_key='finance.cash_position.gl_balance'),
        AIMetric('restricted', unit='amount'),
        AIMetric('outstanding_cheques', unit='amount'),
        AIMetric('available', unit='amount', definition_key='finance.cash_position.available'),
        AIMetric('concentration_pct', unit='percent'),
        AIMetric('concentrated', unit='boolean'),
    )
    ai_list_field = 'rows'

    def build(self):
        refusal = self.guard(rows=[], totals=None)
        if refusal is not None:
            return refusal

        company = self._company()
        if company is None:
            return self.unavailable(
                'This company has no ERP record, so its bank accounts cannot be read.',
                rows=[], totals=None,
            )

        # Asked before the service runs, so "no bank accounts" is a setup
        # answer rather than a row of zeros that reads as an empty treasury.
        if not BankAccount.objects.filter(company=company, is_active=True).exists():
            return self.unavailable(
                'No active bank account is set up for this company, so there is '
                'no cash position to read. Add one under Bank Management.',
                rows=[], totals=None,
            )

        as_of = self.context.as_of
        position = CashPositionService().company_position(company, as_of=as_of)
        totals = position['totals']

        # One extra query rather than reusing the service's `concentration`,
        # which recomputes the whole position to sort it.
        named = self._names(company)
        rows = sorted(
            position['accounts'],
            key=lambda row: to_decimal(row['available']),
            reverse=True,
        )

        available_total = to_decimal(totals['available'])
        top = rows[0] if rows else None
        concentration = (
            ratio(to_decimal(top['available']), available_total)
            if top and available_total > 0 else None
        )

        return self.ok(
            as_of=as_of.isoformat() if as_of else None,
            by='bank_account',
            rows=[{
                'key': row['bank_account'],
                'label': named.get(row['bank_account'], row['account_number']),
                'account_number': row['account_number'],
                'value': money(row['available']),
                'gl_balance': money(row['gl_balance']),
                'restricted': money(row['restricted']),
                'outstanding_cheques': money(row['outstanding_cheques']),
            } for row in rows],
            totals={
                'gl_balance': money(totals['gl_balance']),
                'restricted': money(totals['restricted']),
                'outstanding_cheques': money(totals['outstanding_cheques']),
                'available': money(totals['available']),
            },
            concentration_pct=concentration,
            concentrated=bool(concentration and concentration >= CONCENTRATION_THRESHOLD),
            concentration_account=named.get(top['bank_account']) if top else None,
            basis=(
                'Available is the GL balance less active restricted-cash tags. '
                'Outstanding cheques are shown as a reconciliation memo and are '
                'NOT deducted: issuing a cheque already credits the bank account, '
                'so subtracting them again would double-count.'
            ),
        )

    def _names(self, company):
        """`{id: readable name}` for the company's active accounts, in one query."""
        rows = BankAccount.objects.filter(
            company=company, is_active=True,
        ).select_related('bank').values_list(
            'id', 'account_name', 'account_number', 'bank__name',
        )
        names = {}
        for account_id, account_name, number, bank_name in rows:
            label = account_name or number or ''
            names[str(account_id)] = f'{bank_name} · {label}' if bank_name else label
        return names


@register
class CashForecastProvider(LiquidityProvider):
    """`finance.cash_forecast` -- the latest generated forecast, read back."""

    key = 'finance.cash_forecast'
    widget = 'finance.cash_forecast'
    cache_ttl = TTL_LIVE

    ai_summary = (
        'The most recent generated cash forecast, read back as it was left: '
        'opening and projected closing balance, and the date cover runs out '
        'if it goes negative within the horizon.'
    )
    ai_metrics = (
        AIMetric('opening_balance', unit='amount'),
        AIMetric('closing_balance', unit='amount'),
        AIMetric('horizon', unit='days'),
        AIMetric('stale_days', unit='days'),
        AIMetric('runway_days', unit='days'),
    )

    def build(self):
        refusal = self.guard(buckets=[])
        if refusal is not None:
            return refusal

        company = self._company()
        if company is None:
            return self.unavailable(
                'This company has no ERP record, so no forecast can be read.',
                buckets=[],
            )

        forecast = (CashForecast.objects
                    .filter(company=company)
                    .order_by('-as_of', '-generated_at')
                    .first())

        if forecast is None:
            return self.unavailable(
                'No cash forecast has been generated for this company yet. '
                'Generate one from Cash Management to see a projected balance '
                'and the date cover runs out.',
                buckets=[],
            )

        # One grouped query: several sources (payables, loans, treasury) can
        # contribute to the same date, and the running balance has to be walked
        # in date order regardless.
        grouped = (forecast.lines
                   .values('bucket_date')
                   .annotate(inflow=Sum('inflow'), outflow=Sum('outflow'))
                   .order_by('bucket_date'))

        running = to_decimal(forecast.opening_balance)
        buckets = []
        first_negative = None
        for row in grouped:
            inflow = to_decimal(row['inflow'])
            outflow = to_decimal(row['outflow'])
            net = inflow - outflow
            running += net
            if first_negative is None and running < ZERO:
                first_negative = row['bucket_date']
            buckets.append({
                'bucket': row['bucket_date'].isoformat(),
                'label': row['bucket_date'].strftime('%d %b'),
                'inflow': money(inflow),
                'outflow': money(outflow),
                'net': money(net),
                'running_balance': money(running),
            })

        return self.ok(
            available=True,
            as_of=forecast.as_of.isoformat() if forecast.as_of else None,
            horizon=forecast.horizon,
            generated_at=forecast.generated_at.isoformat() if forecast.generated_at else None,
            stale_days=self._age_days(forecast.as_of),
            opening_balance=money(forecast.opening_balance),
            closing_balance=money(running),
            buckets=buckets,
            first_negative_date=first_negative.isoformat() if first_negative else None,
            runway_days=self._runway(first_negative, forecast.as_of),
            basis=(
                'The most recent forecast generated for this company, read as it '
                'was left. It is not recomputed on view -- generating a forecast '
                'writes rows, and a dashboard must not.'
            ),
            sources_note=(
                'Built from open payables, loan repayment schedules and treasury '
                'maturities. It does not know about anything not yet recorded.'
            ),
        )

    @staticmethod
    def _age_days(as_of):
        """How stale the forecast is, so a reader can weigh it."""
        if not as_of:
            return None
        return max(0, (date.today() - as_of).days)

    @staticmethod
    def _runway(first_negative, as_of):
        """
        Days until the projected balance first goes negative, or `None`.

        `None` means the forecast never goes negative within its horizon --
        which is not the same as "infinite runway" and is why the frontend
        prints the horizon alongside rather than a reassuring number.
        """
        if not first_negative or not as_of:
            return None
        return max(0, (first_negative - as_of).days)
