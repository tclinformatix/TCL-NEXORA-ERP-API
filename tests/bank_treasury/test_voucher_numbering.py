"""Voucher (JournalEntry) numbering: doc_no is committed at creation and post_entry is
idempotent — it assigns a code only when missing, never overwrites, never burns numbers."""

from datetime import date, datetime, timezone as dt_timezone
from decimal import Decimal

from accounting.models import FiscalYear, JournalEntry, JournalLine, JournalSequence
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
        a = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24))
        b = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24))
        self.assertEqual(a, f'{self.cheque_journal.sequence_prefix}-2609-0001')
        self.assertEqual(b, f'{self.cheque_journal.sequence_prefix}-2609-0002')

    def test_next_doc_no_recreates_missing_sequence(self):
        JournalSequence.objects.filter(journal=self.cheque_journal).delete()
        code = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24))
        self.assertEqual(code, f'{self.cheque_journal.sequence_prefix}-2609-0001')

    def test_label_is_the_fiscal_year_end_year(self):
        self._july_to_june_calendar()
        self.assertEqual(FiscalYear.label_for(self.company, date(2025, 8, 10)), 2026)
        self.assertEqual(FiscalYear.label_for(self.company, date(2026, 6, 30)), 2026)
        self.assertEqual(FiscalYear.label_for(self.company, date(2026, 7, 1)), 2027)

    def test_numbering_resets_on_voucher_date_month_and_resumes_without_reuse(self):
        prefix = self.cheque_journal.sequence_prefix

        def issue(voucher_date):
            number = JournalSequence.next_doc_no(self.cheque_journal, voucher_date)
            JournalEntry.objects.create(
                company=self.company, journal=self.cheque_journal, date=TODAY,
                period=self.period, currency=self.currency, doc_no=number,
            )
            return number

        self.assertEqual(issue(date(2026, 9, 24)), f'{prefix}-2609-0001')
        self.assertEqual(issue(date(2026, 10, 1)), f'{prefix}-2610-0001')
        self.assertEqual(issue(date(2026, 9, 25)), f'{prefix}-2609-0002')

    def test_existing_monthly_numbers_set_the_next_serial(self):
        JournalEntry.objects.create(
            company=self.company, journal=self.cheque_journal, date=TODAY,
            period=self.period, currency=self.currency,
            doc_no=f'{self.cheque_journal.sequence_prefix}-2609-0179',
        )
        code = JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24))
        self.assertEqual(code, f'{self.cheque_journal.sequence_prefix}-2609-0180')

    def test_late_import_advances_an_active_monthly_sequence(self):
        prefix = self.cheque_journal.sequence_prefix
        self.assertEqual(
            JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24)),
            f'{prefix}-2609-0001',
        )
        JournalEntry.objects.create(
            company=self.company, journal=self.cheque_journal, date=TODAY,
            period=self.period, currency=self.currency, doc_no=f'{prefix}-2609-0179',
        )
        self.assertEqual(
            JournalSequence.next_doc_no(self.cheque_journal, date(2026, 9, 24)),
            f'{prefix}-2609-0180',
        )

    def test_timestamp_uses_local_month(self):
        created_at = datetime(2026, 8, 31, 19, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(JournalSequence.period_key(created_at), 2609)

    def test_period_key_reads_an_iso_voucher_date(self):
        self.assertEqual(JournalSequence.period_key('2026-03-15'), 2603)

    def test_post_entry_assigns_doc_no_when_missing(self):
        before = self._seq()
        entry = self._submitted_entry(doc_no=None)
        self.engine.post_entry(entry, create=True)
        entry.refresh_from_db()
        self.assertTrue(entry.doc_no)                 # a code was assigned
        self.assertEqual(self._seq(), before + 1)     # exactly one number drawn

    def test_post_entry_numbers_from_voucher_date_not_creation_month(self):
        entry = self._submitted_entry()
        entry.date = date(2026, 8, 9)
        entry.save(update_fields=['date'])
        created_at = datetime(2026, 9, 24, 8, tzinfo=dt_timezone.utc)
        JournalEntry.objects.filter(pk=entry.pk).update(created_at=created_at)
        entry.refresh_from_db()
        self.engine.post_entry(entry, create=True)
        self.assertEqual(entry.doc_no, f'{self.cheque_journal.sequence_prefix}-2608-0001')
        entry.refresh_from_db()
        self.assertEqual(entry.created_at, created_at)  # audit timestamp is untouched

    def test_post_entry_idempotent_keeps_existing_code_without_burning(self):
        before = self._seq()
        entry = self._submitted_entry(doc_no='PRESET-2026-000099')
        self.engine.post_entry(entry, create=True)
        entry.refresh_from_db()
        self.assertEqual(entry.doc_no, 'PRESET-2026-000099')  # not overwritten
        self.assertEqual(self._seq(), before)                 # no number burned
