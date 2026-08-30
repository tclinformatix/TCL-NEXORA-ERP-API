"""
Wave 1a — the accounting scaffolding every later wave posts into.

Currency, ``CompanyAccountingConfig`` and the fiscal calendar are not rows in
the old database; they are settings the old system kept implicitly. They have
to exist before a single account or voucher can be written:

* ``Account.save()`` calls ``get_config()``, so no account can exist without a
  ``CompanyAccountingConfig``.
* ``Journal.default_currency`` is a non-null FK.
* ``JournalEntry`` posting resolves a ``FiscalPeriod`` and refuses a date that
  no OPEN period covers.

The fiscal span is derived from the old data rather than hardcoded — document
dates run Jan 2023 → Dec 2026 (goods receipts carry future dates), and a period
must exist for every one of them or the voucher wave fails halfway through.

Fiscal years run **July → June**, the Bangladesh convention and what the target
database already used before the purge.
"""
from calendar import monthrange
from datetime import date

from django.db import transaction

#: (table, date column) pairs used to work out how far the calendar must reach.
DATE_SOURCES = (
    ('Voucher', 'VoucherDate'),
    ('Erp.Requisition', 'RequisitionDate'),
    ('Erp.PurchaseOrder', 'PurchaseDate'),
    ('Erp.MaterialReceive', 'ReceivedDate'),
    ('Erp.IssueMasterInfo', 'IssueDate'),
    ('Erp.StockAdjust', 'AdjustDate'),
    ('Erp.ChequeRegister', 'ChequeDate'),
)

FISCAL_START_MONTH = 7  # July
FISCAL_START_DAY = 1

MONTH_NAMES = ('January', 'February', 'March', 'April', 'May', 'June',
               'July', 'August', 'September', 'October', 'November', 'December')


class AccountingFoundation:
    module = 'accounting_foundation'

    def __init__(self, cursor, config, *, run=None, dry_run=False, stdout=None):
        self.cursor = cursor
        self.config = config
        self.run = run
        self.dry_run = dry_run
        self._stdout = stdout
        self.stats = {
            'source_rows': 0, 'created': 0, 'updated': 0,
            'unchanged': 0, 'skipped': 0, 'failed': 0,
            'fiscal_years': 0, 'fiscal_periods': 0,
        }

    def log(self, message):
        (self._stdout.write if self._stdout else print)(message)

    # ------------------------------------------------------------------ dates

    def document_date_span(self):
        """Earliest and latest document date across every dated old table."""
        earliest = latest = None
        for table, column in DATE_SOURCES:
            self.cursor.execute("SELECT OBJECT_ID(?)", table)
            if self.cursor.fetchone()[0] is None:
                continue
            self.cursor.execute(
                "SELECT COUNT(*) FROM sys.columns "
                "WHERE object_id = OBJECT_ID(?) AND name = 'CompanyId'", table)
            where = (f" WHERE CompanyId = {self.config.COMPANY_ID_OLD}"
                     if self.cursor.fetchone()[0] else "")
            try:
                self.cursor.execute(
                    f"SELECT MIN([{column}]), MAX([{column}]) FROM {table}{where}")
                low, high = self.cursor.fetchone()
            except Exception:
                continue
            for value in (low, high):
                if value is None:
                    continue
                value = value.date() if hasattr(value, 'date') else value
                earliest = value if earliest is None or value < earliest else earliest
                latest = value if latest is None or value > latest else latest

        today = date.today()
        earliest = earliest or today
        latest = latest or today
        # Always cover today, so post-migration entries have an open period.
        latest = max(latest, today)
        return earliest, latest

    @staticmethod
    def fiscal_year_bounds(for_date):
        """The July–June fiscal year containing ``for_date``."""
        year = for_date.year if for_date.month >= FISCAL_START_MONTH else for_date.year - 1
        return (date(year, FISCAL_START_MONTH, FISCAL_START_DAY),
                date(year + 1, FISCAL_START_MONTH, FISCAL_START_DAY) -
                _one_day())

    # --------------------------------------------------------------- currency

    def ensure_currency(self):
        from accounting.models import Currency
        company = self.config.COMPANY

        wanted = [
            {'code': 'BDT', 'name': 'Bangladeshi Taka', 'symbol': '৳', 'precision': 2},
            {'code': 'USD', 'name': 'US Dollar', 'symbol': '$', 'precision': 2},
        ]
        primary = None
        for spec in wanted:
            currency = Currency.objects.filter(company=company, code=spec['code']).first()
            if currency is None:
                if self.dry_run:
                    self.log(f"  would create currency {spec['code']}")
                    self.stats['created'] += 1
                    if spec['code'] == 'BDT':
                        primary = None
                    continue
                currency = Currency.objects.create(company=company, **spec)
                self.stats['created'] += 1
                self.log(f"  currency {spec['code']} created")
            else:
                self.stats['unchanged'] += 1
            if spec['code'] == 'BDT':
                primary = currency
        return primary

    # ----------------------------------------------------------------- config

    def ensure_config(self, currency):
        from accounting.models import CompanyAccountingConfig
        company = self.config.COMPANY

        existing = CompanyAccountingConfig.objects.filter(company=company).first()
        if existing:
            # The pre-purge config claimed a January fiscal start while its only
            # fiscal year ran July–June. Correct it rather than inherit it.
            changed = []
            if existing.fiscal_year_start_month != FISCAL_START_MONTH:
                existing.fiscal_year_start_month = FISCAL_START_MONTH
                changed.append('fiscal_year_start_month')
            if existing.fiscal_year_start_day != FISCAL_START_DAY:
                existing.fiscal_year_start_day = FISCAL_START_DAY
                changed.append('fiscal_year_start_day')
            if changed and not self.dry_run:
                existing.save(update_fields=changed)
                self.stats['updated'] += 1
                self.log(f"  accounting config corrected: {', '.join(changed)}")
            else:
                self.stats['unchanged'] += 1
            return existing

        if self.dry_run:
            self.log("  would create CompanyAccountingConfig")
            self.stats['created'] += 1
            return None

        config = CompanyAccountingConfig.objects.create(
            company=company,
            currency=currency,
            coa_type='SINGLE',
            code_format='HIERARCHICAL',
            spacing_strategy='INTELLIGENT',
            # The old COA is six levels deep: Head1..Head5 plus HeadGL.
            max_hierarchy_depth=6,
            allow_transactions_on_header=False,
            enforce_parent_type_match=True,
            fiscal_year_start_month=FISCAL_START_MONTH,
            fiscal_year_start_day=FISCAL_START_DAY,
            enable_multi_currency=False,
            industry_template='CONSTRUCTION',
        )
        self.stats['created'] += 1
        self.log("  CompanyAccountingConfig created (SINGLE / HIERARCHICAL / depth 6)")
        return config

    # ---------------------------------------------------------- fiscal calendar

    def ensure_fiscal_calendar(self):
        from accounting.models import FiscalPeriod, FiscalYear
        company = self.config.COMPANY

        earliest, latest = self.document_date_span()
        first_start, _ = self.fiscal_year_bounds(earliest)
        _, last_end = self.fiscal_year_bounds(latest)
        self.log(f"  documents span {earliest} .. {latest}")
        self.log(f"  fiscal calendar {first_start} .. {last_end}")

        today = date.today()
        current_start, _ = self.fiscal_year_bounds(today)

        start = first_start
        while start <= last_end:
            fy_start, fy_end = self.fiscal_year_bounds(start)
            is_current = fy_start == current_start

            existing = FiscalYear.objects.filter(
                company=company, start_date=fy_start, end_date=fy_end
            ).first()

            if existing is None:
                if self.dry_run:
                    months = self._month_count(fy_start, fy_end)
                    self.log(f"    would create FY {fy_start} .. {fy_end}"
                             f" with {months} monthly periods"
                             f"{' (active)' if is_current else ''}")
                    self.stats['fiscal_years'] += 1
                    self.stats['fiscal_periods'] += months
                    start = fy_end + _one_day()
                    continue
                with transaction.atomic():
                    existing = FiscalYear.objects.create(
                        company=company,
                        start_date=fy_start,
                        end_date=fy_end,
                        # Exactly one active year per company is enforced by a
                        # partial unique constraint.
                        is_active=is_current,
                        is_closed=False,
                    )
                self.stats['fiscal_years'] += 1
                self.stats['created'] += 1
                self.log(f"    FY {fy_start} .. {fy_end}"
                         f"{' (active)' if is_current else ''}")
            else:
                self.stats['unchanged'] += 1

            if existing is not None:
                self._ensure_periods(existing, FiscalPeriod)

            start = fy_end + _one_day()

    @staticmethod
    def _month_count(start, end):
        return (end.year - start.year) * 12 + (end.month - start.month) + 1

    def _ensure_periods(self, fiscal_year, FiscalPeriod):
        """One OPEN monthly period per month of the fiscal year."""
        existing = {
            p.name for p in FiscalPeriod.objects.filter(fiscal_year=fiscal_year)
        }
        cursor_date = fiscal_year.start_date
        while cursor_date <= fiscal_year.end_date:
            last_day = monthrange(cursor_date.year, cursor_date.month)[1]
            period_end = min(date(cursor_date.year, cursor_date.month, last_day),
                             fiscal_year.end_date)
            name = f"{MONTH_NAMES[cursor_date.month - 1]} {cursor_date.year}"

            if name not in existing:
                if self.dry_run:
                    self.stats['fiscal_periods'] += 1
                else:
                    FiscalPeriod.objects.create(
                        fiscal_year=fiscal_year,
                        name=name,
                        start_date=cursor_date,
                        end_date=period_end,
                        status='OPEN',
                    )
                    self.stats['fiscal_periods'] += 1
                    self.stats['created'] += 1

            cursor_date = period_end + _one_day()

    # -------------------------------------------------------------------- run

    def migrate(self):
        self.log("  [foundation] currency / accounting config / fiscal calendar")
        currency = self.ensure_currency()
        self.ensure_config(currency)
        self.ensure_fiscal_calendar()
        self.log(f"  fiscal years: {self.stats['fiscal_years']}, "
                 f"periods: {self.stats['fiscal_periods']}")
        return self.stats


def _one_day():
    from datetime import timedelta
    return timedelta(days=1)
