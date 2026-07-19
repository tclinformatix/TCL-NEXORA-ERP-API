"""Voucher (JournalEntry) numbering: doc_no is committed at creation and post_entry is
idempotent — it assigns a code only when missing, never overwrites, never burns numbers."""

from decimal import Decimal

from accounting.models import JournalEntry, JournalLine, JournalSequence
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

    def test_next_doc_no_is_consecutive(self):
        a = JournalSequence.next_doc_no(self.cheque_journal, TODAY.year)
        b = JournalSequence.next_doc_no(self.cheque_journal, TODAY.year)
        self.assertTrue(a.endswith('000001'), a)
        self.assertTrue(b.endswith('000002'), b)

    def test_next_doc_no_recreates_missing_sequence(self):
        JournalSequence.objects.filter(journal=self.cheque_journal).delete()
        code = JournalSequence.next_doc_no(self.cheque_journal, TODAY.year)
        self.assertTrue(code.endswith('000001'), code)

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
