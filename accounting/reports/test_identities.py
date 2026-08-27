"""
The accounting identities, asserted against a seeded ledger.

These are the tests that matter. A trial balance that does not balance, a balance sheet that does
not balance, an income statement whose bottom line disagrees with the balance sheet's profit
line, or a reversal that leaves a phantom balance — each produces a *plausible-looking wrong
number*, which is the worst failure mode an accounting system has. None of them raises.

Kept separate from ``tests.py`` because these need a database and those do not, so the structural
regression suite stays instant.
"""

from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.request import Request
from rest_framework.test import APIRequestFactory, force_authenticate

from accounting.models import (
    Account, Currency, FiscalPeriod, FiscalYear, Journal, JournalEntry, JournalLine,
)
from accounting.reports.base import domain
from cost_center.models import CostCenter
from snapshot.models import CompanyModelSnapShot

from report_engine.sections import is_marker

ZERO = Decimal('0')


class LedgerFixture(TestCase):
    """A small but complete ledger: a two-level chart, a fiscal year, and balanced vouchers."""

    @classmethod
    def setUpTestData(cls):
        cls.company = CompanyModelSnapShot.objects.create(
            company_name='Identity Test Ltd', company_short_name='ITL', reference_id='ITL-1')
        cls.other_company = CompanyModelSnapShot.objects.create(
            company_name='Out Of Scope Ltd', company_short_name='OOS', reference_id='OOS-1')

        cls.currency = Currency.objects.create(
            company=cls.company, code='BDT', name='Taka', symbol='Tk', precision=2)
        cls.year = FiscalYear.objects.create(
            company=cls.company, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31),
            is_active=True)
        cls.period = FiscalPeriod.objects.create(
            fiscal_year=cls.year, name='January 2026',
            start_date=date(2026, 1, 1), end_date=date(2026, 1, 31))
        cls.journal = Journal.objects.create(
            company=cls.company, code='GJ', name='General Journal', category='GENERAL',
            sequence_prefix='GJ', default_currency=cls.currency)
        cls.cost_center = CostCenter.objects.create(
            company=cls.company, cost_center_name='Head Office')

        # A two-level chart covering both account-type schemes, so the statement classification
        # is exercised across the overlap (domain trap 3).
        cls.assets = cls._account('1', 'Assets', 'ASSET', is_header=True)
        cls.bank = cls._account('11', 'Bank', 'ASSET', parent=cls.assets)
        cls.receivable = cls._account('12', 'Receivables', 'ASSET', parent=cls.assets)
        cls.liabilities = cls._account('2', 'Liabilities', 'EQUITY & LIABILITIES', is_header=True)
        cls.payable = cls._account('21', 'Payables', 'EQUITY & LIABILITIES',
                                   parent=cls.liabilities)
        cls.equity = cls._account('6', 'Share Capital', 'EQUITY')
        cls.income = cls._account('3', 'Income', 'INCOME', is_header=True)
        cls.sales = cls._account('31', 'Sales', 'INCOME', parent=cls.income)
        cls.expenditure = cls._account('4', 'Expenditure', 'EXPENDITURE', is_header=True)
        cls.rent = cls._account('41', 'Rent', 'EXPENDITURE', parent=cls.expenditure)

        # Opening capital: bank 1,000 against equity 1,000.
        cls._voucher('GJ-2026-000001', date(2026, 1, 2),
                     [(cls.bank, '1000', '0'), (cls.equity, '0', '1000')])
        # Credit sale of 500.
        cls._voucher('GJ-2026-000002', date(2026, 1, 10),
                     [(cls.receivable, '500', '0'), (cls.sales, '0', '500')])
        # Rent of 200 on credit.
        cls._voucher('GJ-2026-000003', date(2026, 1, 15),
                     [(cls.rent, '200', '0'), (cls.payable, '0', '200')])

        cls.user = get_user_model().objects.create_superuser(
            username='identity-tester', email='identity@example.com', password='x')

    # ── helpers ─────────────────────────────────────────────────────────────
    @classmethod
    def _account(cls, code, name, account_type, parent=None, is_header=False):
        """
        ``Account.save()`` calls ``full_clean()``, and ``normal_balance`` — though it defaults to
        the empty string — is not allowed to be blank by that validation. Production charts are
        nonetheless full of blank ones (they are written by paths that bypass ``full_clean``,
        such as the COA sync and bulk import), which is exactly why domain trap 2 says to derive
        it. The fixture satisfies the validator here and
        :meth:`_blank_out_normal_balance` reproduces the real-world blank state.
        """
        return Account.objects.create(
            company=cls.company, code=code, name=name, account_type=account_type,
            normal_balance=domain.normal_balance_of(
                type('Stub', (), {'account_type': account_type, 'normal_balance': ''})()),
            parent=parent, is_header=is_header, created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM')

    @staticmethod
    def _blank_out_normal_balance():
        """Reproduce the production state: ``normal_balance`` blank on every account."""
        Account.objects.update(normal_balance='')

    @classmethod
    def _voucher(cls, doc_no, on_date, lines, status='POSTED'):
        entry = JournalEntry.objects.create(
            company=cls.company, journal=cls.journal, date=on_date, period=cls.period,
            doc_no=doc_no, status=status, currency=cls.currency, narration=f'Test {doc_no}')
        for account, debit, credit in lines:
            JournalLine.objects.create(
                entry=entry, account=account, cost_center=cls.cost_center,
                debit=Decimal(debit), credit=Decimal(credit))
        return entry

    def _request(self, params):
        raw = APIRequestFactory().get('/api/accounting/reports/probe/preview/', params)
        force_authenticate(raw, user=self.user)
        request = Request(raw)
        request.user = self.user
        return request

    def _params(self, **overrides):
        params = {'company_id': str(self.company.pk), 'date_from': '2026-01-01',
                  'date_to': '2026-12-31', 'depth': 'full'}
        params.update(overrides)
        return params

    def _build(self, report_class, **overrides):
        params = self._params(**overrides)
        return report_class(self._request(params)).preview(params)

    @staticmethod
    def _detail_table(prepared):
        for section in prepared['sections']:
            if section.get('kind') == 'table':
                return section
        raise AssertionError('report has no detail table')

    def _column_total(self, prepared, key):
        """Sum a detail column over real rows only — marker rows are not data."""
        table = self._detail_table(prepared)
        return sum((row.get(key) or ZERO for row in table['rows'] if not is_marker(row)), ZERO)

    @staticmethod
    def _card(prepared, label):
        for section in prepared['sections']:
            if section.get('kind') == 'cards':
                for item in section['items']:
                    if item['label'] == label:
                        return item['value']
        raise AssertionError(f'no card labelled {label!r}')


class TrialBalanceIdentityTests(LedgerFixture):

    def test_trial_balance_balances(self):
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        prepared = self._build(TrialBalanceReport)
        debit = self._column_total(prepared, 'closing_debit')
        credit = self._column_total(prepared, 'closing_credit')
        self.assertEqual(debit, credit, f'closing Dr {debit} != Cr {credit}')
        self.assertGreater(debit, ZERO, 'fixture produced no balances at all')

    def test_period_movement_balances(self):
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        prepared = self._build(TrialBalanceReport)
        self.assertEqual(self._column_total(prepared, 'period_debit'),
                         self._column_total(prepared, 'period_credit'))

    def test_out_of_balance_card_reads_zero(self):
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        prepared = self._build(TrialBalanceReport)
        self.assertIn(self._card(prepared, 'Out of Balance By'), ('0.000', '-0.000'))

    def test_balances_at_every_depth(self):
        """A depth limit changes which rows print, never what they add up to."""
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        for depth in ('summary', 'standard', 'detailed', 'full'):
            with self.subTest(depth=depth):
                prepared = self._build(TrialBalanceReport, depth=depth)
                self.assertEqual(self._column_total(prepared, 'closing_debit'),
                                 self._column_total(prepared, 'closing_credit'))

    def test_reversal_nets_to_zero(self):
        """
        Domain trap 1. A reversal posts a POSTED mirror and flips the original to REVERSED.
        Summing POSTED alone would leave a phantom balance of exactly the reversed amount.
        """
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        before = self._build(TrialBalanceReport)
        rent_before = self._column_total(before, 'closing_debit')

        original = self._voucher('GJ-2026-000004', date(2026, 2, 1),
                                 [(self.rent, '750', '0'), (self.payable, '0', '750')])
        mirror = JournalEntry.objects.create(
            company=self.company, journal=self.journal, date=date(2026, 2, 2),
            period=self.period, doc_no='GJ-2026-000005', status='POSTED',
            currency=self.currency, reversal_of=original, narration='Reversal')
        JournalLine.objects.create(entry=mirror, account=self.rent,
                                   cost_center=self.cost_center, debit=ZERO, credit=Decimal('750'))
        JournalLine.objects.create(entry=mirror, account=self.payable,
                                   cost_center=self.cost_center, debit=Decimal('750'), credit=ZERO)
        original.status = 'REVERSED'
        original.save(update_fields=['status'])

        after = self._build(TrialBalanceReport)
        self.assertEqual(self._column_total(after, 'closing_debit'), rent_before,
                         'a reversed voucher and its mirror must net to zero')
        self.assertEqual(self._column_total(after, 'closing_debit'),
                         self._column_total(after, 'closing_credit'))

    def test_balances_with_normal_balance_blank_everywhere(self):
        """
        Domain trap 2. Production charts carry a blank ``normal_balance``; a report that read it
        instead of deriving from ``account_type`` would put every balance in the wrong column
        and the trial balance would stop balancing.
        """
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        expected = self._column_total(self._build(TrialBalanceReport), 'closing_debit')
        self._blank_out_normal_balance()

        prepared = self._build(TrialBalanceReport)
        self.assertEqual(self._column_total(prepared, 'closing_debit'), expected)
        self.assertEqual(self._column_total(prepared, 'closing_debit'),
                         self._column_total(prepared, 'closing_credit'))

    def test_drafts_are_excluded_unless_asked_for(self):
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        baseline = self._column_total(self._build(TrialBalanceReport), 'period_debit')
        self._voucher('GJ-2026-000009', date(2026, 3, 1),
                      [(self.rent, '99', '0'), (self.payable, '0', '99')], status='DRAFT')

        self.assertEqual(self._column_total(self._build(TrialBalanceReport), 'period_debit'),
                         baseline, 'a draft voucher must not reach the ledger')

        provisional = self._build(TrialBalanceReport, include_unposted='true')
        self.assertEqual(self._column_total(provisional, 'period_debit'),
                         baseline + Decimal('99'))

    def test_another_companys_ledger_is_never_included(self):
        from accounting.reports.trial_balance.utils import TrialBalanceReport

        baseline = self._column_total(self._build(TrialBalanceReport), 'closing_debit')
        foreign_currency = Currency.objects.create(
            company=self.other_company, code='USD', name='Dollar', symbol='$', precision=2)
        foreign_year = FiscalYear.objects.create(
            company=self.other_company, start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))
        foreign_period = FiscalPeriod.objects.create(
            fiscal_year=foreign_year, name='Jan', start_date=date(2026, 1, 1),
            end_date=date(2026, 1, 31))
        foreign_journal = Journal.objects.create(
            company=self.other_company, code='OJ', name='Other Journal',
            sequence_prefix='OJ', default_currency=foreign_currency)
        foreign_account = Account.objects.create(
            company=self.other_company, code='9', name='Foreign Cash', account_type='ASSET',
            normal_balance='DEBIT', created_by_user_type='SYSTEM',
            updated_by_user_type='SYSTEM')
        foreign_cost_center = CostCenter.objects.create(
            company=self.other_company, cost_center_name='Elsewhere')
        entry = JournalEntry.objects.create(
            company=self.other_company, journal=foreign_journal, date=date(2026, 1, 5),
            period=foreign_period, doc_no='OJ-2026-000001', status='POSTED',
            currency=foreign_currency)
        JournalLine.objects.create(entry=entry, account=foreign_account,
                                   cost_center=foreign_cost_center, debit=Decimal('9999'),
                                   credit=ZERO)

        self.assertEqual(self._column_total(self._build(TrialBalanceReport), 'closing_debit'),
                         baseline, "another company's ledger leaked into the report")

    def test_unpermitted_company_is_refused(self):
        """
        The hole ``AccountBalanceUtils.__init__`` leaves open: it takes a raw company id and
        fetches it with no permission check at all.
        """
        from django.core.exceptions import ValidationError

        from accounting.reports.trial_balance.utils import TrialBalanceReport

        limited = get_user_model().objects.create_user(
            username='limited', email='limited@example.com', password='x')
        params = self._params(company_id=str(self.other_company.pk))
        raw = APIRequestFactory().get('/x/', params)
        force_authenticate(raw, user=limited)
        request = Request(raw)
        request.user = limited

        with self.assertRaises(ValidationError):
            TrialBalanceReport(request).preview(params)


class StatementCrossFootTests(LedgerFixture):

    def test_balance_sheet_balances(self):
        from accounting.reports.balance_sheet.utils import BalanceSheetReport

        prepared = self._build(BalanceSheetReport)
        self.assertIn(self._card(prepared, 'Assets − (Liabilities + Equity)'),
                      ('0.000', '-0.000'))

    def test_balance_sheet_profit_equals_income_statement_bottom_line(self):
        """
        Both come from the same calculation, so a divergence means one of them stopped using it.
        """
        from report_engine.formatting import fmt_number

        from accounting.reports.balance_sheet.utils import BalanceSheetReport
        from accounting.reports.income_statement.utils import IncomeStatementReport

        balance_sheet = self._build(BalanceSheetReport)
        income_statement = self._build(IncomeStatementReport)

        profit_row = None
        for section in balance_sheet['sections']:
            for row in section.get('rows', []):
                if isinstance(row, dict) and 'Profit / (loss) for the period' in str(
                        row.get('particulars', '')):
                    profit_row = row
        self.assertIsNotNone(profit_row, 'balance sheet is missing its derived profit line')
        self.assertEqual(fmt_number(profit_row['amount']),
                         self._card(income_statement, 'Profit / (Loss)'))

    def test_income_statement_reports_movement_not_cumulative_balance(self):
        """
        Domain trap 5. With no year-end close, a cumulative balance would drag every prior year
        into the current one, so a window that excludes the postings must report nil.
        """
        from accounting.reports.income_statement.utils import IncomeStatementReport

        prepared = self._build(IncomeStatementReport,
                               date_from='2027-01-01', date_to='2027-12-31')
        self.assertEqual(self._card(prepared, 'Revenue'), '0.000')
        self.assertEqual(self._card(prepared, 'Expenses'), '0.000')

    def test_equity_statement_closing_matches_balance_sheet_equity(self):
        from accounting.reports.balance_sheet.utils import BalanceSheetReport
        from accounting.reports.equity_changes.utils import EquityChangesReport

        balance_sheet = self._build(BalanceSheetReport)
        equity = self._build(EquityChangesReport)
        self.assertEqual(self._card(balance_sheet, 'Total Equity'),
                         self._card(equity, 'Closing Equity'))

    def test_cash_flow_reconciles_to_the_movement_in_cash(self):
        """
        Double entry makes this impossible to fail unless the classifier double-counts or drops
        an account — which is exactly what it is here to catch.
        """
        from accounting.reports.cash_flow_statement.utils import CashFlowStatementReport

        prepared = self._build(CashFlowStatementReport)
        for section in prepared['sections']:
            if section.get('kind') == 'note' and section.get('header') == 'Reconciliation':
                self.assertIn('sum exactly', section['text'],
                              'cash flow sections do not reconcile to the cash movement')
                return
        raise AssertionError('cash flow statement has no reconciliation note')


class RollupAgreementTests(LedgerFixture):
    """The new set-based roll-up must agree with the explorer's recursive walk."""

    def test_tree_rollup_matches_account_balance_utils(self):
        from accounting.accounting_movement.utils.account_balance_utils import AccountBalanceUtils
        from accounting.reports.base.gl import AccountTree, GLQuery

        scope = {'coa_entity_type': '', 'coa_entity_id': '', 'reference_id': ''}
        tree = AccountTree(self.company, scope)
        gl = GLQuery(self.company, scope)
        rolled = tree.rollup(gl.balances_as_of(date(2026, 12, 31)))

        legacy = AccountBalanceUtils(
            request=None, company_id=str(self.company.pk),
            start_date=date(2026, 1, 1), end_date=date(2026, 12, 31))

        for account in (self.assets, self.income, self.expenditure):
            with self.subTest(account=account.code):
                descendants = legacy._get_all_descendant_ids(account)
                self.assertEqual(descendants, tree.descendants_of(account.id),
                                 'the two subtree walks disagree')

        # A header's balance is the sum of its leaves.
        self.assertEqual(rolled[self.assets.id],
                         rolled[self.bank.id] + rolled[self.receivable.id])

    def test_no_subtotal_closes_an_unopened_group(self):
        """
        A ``subtotal_row`` must never be emitted while no ``group_row`` is open.

        This is not a style rule. The Excel renderer resolves a subtotal's ``=SUBTOTAL(9, …)``
        range from the banner it closes; with the stack empty it silently falls back to the
        *first row of the table*, so the workbook computes a different number from the PDF
        generated beside it — with no error anywhere. It shipped in three statements at once
        before this test existed.

        The mirror case — a banner left open at the end of a table — is deliberately allowed. A
        band whose total would be meaningless (a group of ratios; the cash reconciliation block,
        where summing an opening balance with a movement and a closing balance produces nothing)
        is written with no closing subtotal on purpose. That leaves an Excel outline bracket
        running to the end of the data, which is harmless and arguably correct; it cannot
        misstate a figure, because there is no figure.
        """
        from report_engine.sections import is_group_row, is_subtotal_row

        from accounting.reports.urls import router

        for prefix, viewset, _ in router.registry:
            report_class = getattr(viewset, 'report_class', None)
            if report_class is None:
                continue
            with self.subTest(report=prefix):
                prepared = self._build(report_class)
                for section in prepared['sections']:
                    if section.get('kind') != 'table':
                        continue
                    open_groups = 0
                    for index, row in enumerate(section['rows']):
                        if is_group_row(row):
                            open_groups += 1
                        elif is_subtotal_row(row):
                            self.assertGreater(
                                open_groups, 0,
                                f"{prefix}: subtotal {row.get('__label__')!r} at row {index} "
                                f"closes no open group — Excel would resolve its SUBTOTAL range "
                                f"from the top of the table and disagree with the PDF")
                            open_groups -= 1

    def test_every_report_renders_to_pdf_and_excel(self):
        """
        A report that builds but cannot render is still broken. Both exporters walk the same
        section spec, so this also catches a section a report emits that the renderers reject.
        """
        from accounting.reports.urls import router

        for prefix, viewset, _ in router.registry:
            report_class = getattr(viewset, 'report_class', None)
            if report_class is None:
                continue
            with self.subTest(report=prefix):
                params = self._params()
                request = self._request(params)
                report = report_class(request)
                pdf = report.generate_pdf(params)
                self.assertGreater(len(pdf.content), 1000, 'PDF is suspiciously small')
                excel = report.generate_excel(params)
                self.assertGreater(len(excel.content), 1000, 'workbook is suspiciously small')
                self.assertIn('spreadsheetml', excel['Content-Type'])
