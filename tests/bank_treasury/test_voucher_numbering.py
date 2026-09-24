"""Voucher (JournalEntry) numbering: doc_no is committed at creation and post_entry is
idempotent — it assigns a code only when missing, never overwrites, never burns numbers."""

from datetime import date
from decimal import Decimal

from accounting.models import FiscalPeriod, FiscalYear, JournalEntry, JournalLine, JournalSequence
from accounting.journal.posting_engine import PostingEngine
from tests.bank_treasury.base import BankTreasuryBase, TODAY


class TestVoucherNumbering(BankTreasuryBase):

    def setUp(self):
        self.engine = PostingEngine()

    def _submitted_entry(self, doc_no=None):
        entry = JournalEntry.objects.create(
            company=self.company, journal=self.cheque_journal, date=TODAY,
            period=self.period, currency=self.currency, status='SUBMITTED',
            narration='numbering test', doc_no=doc_no)
        JournalLine.objects.bulk_create([
            JournalLine(entry=entry, line_no=1, account=self.bank_charge,
                        cost_center=self.cost_center, debit=Decimal('100.000'), credit=Decimal('0')),
            JournalLine(entry=entry, line_no=2, account=self.interest_income,
                        cost_center=self.cost_center, debit=Decimal('0'), credit=Decimal('100.000')),
        ])
        return entry

    def _seq(self):
        return JournalSequence.objects.get(journal=self.cheque_journal).current_no

    def _july_to_june_calendar(self):
        """
        Replace the base class's Jan-Dec fiscal year with two real July->June
        ones, so the boundary this numbering actually has to respect exists.
        Returns (fy_2025_26, fy_2026_27).
        """
        FiscalYear.objects.filter(company=self.company).delete()
        first = FiscalYear.objects.create(
            company=self.company, start_date=date(2025, 7, 1),
            end_date=date(2026, 6, 30), is_closed=False)
        second = FiscalYear.objects.create(
            company=self.company, start_date=date(2026, 7, 1),
            end_date=date(2027, 6, 30), is_closed=False)
        return first, second

    def test_next_doc_no_is_consecutive(self):
        a = JournalSequence.next_doc_no(self.cheque_journal, TODAY)
        b = JournalSequence.next_doc_no(self.cheque_journal, TODAY)
        self.assertTrue(a.endswith('000001'), a)
        self.assertTrue(b.endswith('000002'), b)

    def test_next_doc_no_recreates_missing_sequence(self):
        JournalSequence.objects.filter(journal=self.cheque_journal).delete()
        code = JournalSequence.next_doc_no(self.cheque_journal, TODAY)
        self.assertTrue(code.endswith('000001'), code)

    def test_label_is_the_fiscal_year_end_year(self):
        self._july_to_june_calendar()
        self.assertEqual(FiscalYear.label_for(self.company, date(2025, 8, 10)), 2026)
        self.assertEqual(FiscalYear.label_for(self.company, date(2026, 6, 30)), 2026)
        self.assertEqual(FiscalYear.label_for(self.company, date(2026, 7, 1)), 2027)

    def test_numbering_resets_on_the_fiscal_year_boundary_not_the_calendar_one(self):
        self._july_to_june_calendar()
        prefix = self.cheque_journal.sequence_prefix

        # Same fiscal year, either side of 1 January: the run continues.
        first = JournalSequence.next_doc_no(self.cheque_journal, date(2025, 8, 10))
        second = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 5, 30))
        self.assertEqual(first, f"{prefix}-2026-000001")
        self.assertEqual(second, f"{prefix}-2026-000002")

        # Next fiscal year: back to 1.
        third = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 7, 2))
        self.assertEqual(third, f"{prefix}-2027-000001")

    def test_backdated_voucher_does_not_reuse_a_number_in_a_prior_fiscal_year(self):
        prior, current = self._july_to_june_calendar()
        prior_period = FiscalPeriod.objects.create(
            fiscal_year=prior, name='Prior', start_date=prior.start_date,
            end_date=prior.end_date, status='OPEN',
        )
        current_period = FiscalPeriod.objects.create(
            fiscal_year=current, name='Current', start_date=current.start_date,
            end_date=current.end_date, status='OPEN',
        )

        def issue(on_date, period):
            number = JournalSequence.next_doc_no(self.cheque_journal, on_date)
            JournalEntry.objects.create(
                company=self.company, journal=self.cheque_journal, date=on_date,
                period=period, currency=self.currency, doc_no=number,
            )
            return number

        self.assertTrue(issue(date(2026, 5, 1), prior_period).endswith('000001'))
        self.assertTrue(issue(date(2026, 8, 1), current_period).endswith('000001'))
        self.assertTrue(issue(date(2026, 5, 2), prior_period).endswith('000002'))
        self.assertTrue(issue(date(2026, 8, 2), current_period).endswith('000002'))

    def test_date_outside_every_fiscal_year_falls_back_to_the_calendar_year(self):
        self._july_to_june_calendar()
        code = JournalSequence.next_doc_no(self.cheque_journal, date(2019, 3, 4))
        self.assertEqual(code, f"{self.cheque_journal.sequence_prefix}-2019-000001")

    def test_post_entry_assigns_doc_no_when_missing(self):
        before = self._seq()
        entry = self._submitted_entry(doc_no=None)
        self.engine.post_entry(entry, create=True)
        entry.refresh_from_db()
        self.assertTrue(entry.doc_no)                 # a code was assigned
        self.assertEqual(self._seq(), before + 1)     # exactly one number drawn

    def test_post_entry_idempotent_keeps_existing_code_without_burning(self):
        before = self._seq()
        entry = self._submitted_entry(doc_no='PRESET-2026-000099')
        self.engine.post_entry(entry, create=True)
        entry.refresh_from_db()
        self.assertEqual(entry.doc_no, 'PRESET-2026-000099')  # not overwritten
        self.assertEqual(self._seq(), before)                 # no number burned
