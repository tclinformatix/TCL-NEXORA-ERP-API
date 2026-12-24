"""
``VoucherDetailId`` → ``JournalLine`` — the bridge wave 6 never recorded.

Wave 6 wrote one ``MigrationMap`` row per **voucher** and none per voucher
*line*, and nothing in the target carries ``VoucherDetailId``. Wave 12 needs
that link for every one of its 1 729 rows, so it is reconstructed here.

It is reconstructible because wave 6's ``write_lines`` numbers lines by
position::

    JournalLine(entry=entry, line_no=index, ...)
    for index, line in enumerate(resolved, start=1)

over a source query that is ``ORDER BY d.VoucherId, d.VoucherDetailId`` and
filtered to ``IsActive = 1 AND (Debit <> 0 OR Credit <> 0)`` — virtual lines
included since 2026-09-14, matching wave 6.
So a detail's ``line_no`` is its rank inside that filtered, ordered set.

**A reconstructed position is a guess until something confirms it**, and a
wrong one would tick a bank clearance onto an unrelated ledger line — silently,
because both rows are perfectly valid. So nothing here is returned unverified.
Every candidate must agree with the source detail on two independent axes:

* the line's ``account`` equals the account wave 6's COA map gives for that
  detail's ``AccountHeadId``, and
* the line's ``debit`` and ``credit`` equal the detail's, quantised.

A candidate failing either is reported as unresolved rather than returned. The
caller adds a third check by way of ``ReconciliationService``, which refuses a
line that is not on the bank account's own ledger account.

One wrinkle worth naming: wave 6 appends a Suspense *balancing* line to
vouchers whose source does not balance. It is appended after the real lines, so
it never occupies a position a real detail claims — but it is one more reason
the amount check matters, since a plug line carries an amount no detail has.
"""
from ..base.mapping_store import is_pending
from ..base.quantities import money, raw

#: Wave 6's line filter, character for character. If that query ever changes,
#: this one has to change with it or the positions stop lining up — which the
#: verification below would catch as a wall of unresolved rows, not as silence.
LINE_SQL = (
    "SELECT d.VoucherDetailId, d.VoucherId, d.AccountHeadId, "
    "d.DebitAmount, d.CreditAmount "
    "FROM dbo.VoucherDetail d "
    "JOIN dbo.Voucher v ON v.VoucherId = d.VoucherId AND v.CompanyId = ? "
    "WHERE d.IsActive = 1 "
    "  AND (ISNULL(d.DebitAmount,0) <> 0 OR ISNULL(d.CreditAmount,0) <> 0) "
    "ORDER BY d.VoucherId, d.VoucherDetailId"
)

ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'
JOURNAL_MODULE = 'journal'
JOURNAL_ENTITY = 'journal_entries'

#: Journal entry states in which a line is genuinely in the books. A DRAFT
#: entry has not been posted, so ticking it as cleared by the bank would record
#: a clearance on money the ledger says never moved.
POSTED_STATUSES = ('POSTED', 'REVERSED')


class Unresolved(Exception):
    """No trustworthy JournalLine for this voucher detail."""

    def __init__(self, reason, **detail):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class JournalLineBridge:
    """Resolves voucher details to the journal lines wave 6 wrote for them."""

    def __init__(self, cursor, config, *, live=False):
        self.cursor = cursor
        self.config = config
        #: A live wave 12 must use the same approved decisions a live wave 6 did.
        self.live = live
        #: VoucherDetailId -> (VoucherId, line_no)
        self._position = {}
        #: VoucherDetailId -> (AccountHeadId, debit, credit)
        self._source = {}
        #: old VoucherId -> JournalEntry pk
        self._entries = {}
        #: old AccountHeadId -> Account pk
        self._accounts = {}
        #: (entry_pk, line_no) -> dict of the JournalLine's fields
        self._lines = {}
        #: JournalEntry pk -> status
        self._entry_status = {}
        self._loaded = False

    # ------------------------------------------------------------------ load

    def load(self, voucher_ids=None):
        """
        Warm every lookup in a handful of queries.

        ``voucher_ids`` narrows the journal-line fetch to the vouchers wave 12
        actually references — 1 556 of 7 290 — which keeps this to one query
        rather than one per row.
        """
        if self._loaded:
            return
        from ..base.mapping_store import MappingStore

        self._read_positions()

        accounts = MappingStore(ACCOUNTS_MODULE)
        accounts.load(ACCOUNTS_ENTITY)
        journal = MappingStore(JOURNAL_MODULE)
        journal.load(JOURNAL_ENTITY)
        self._accounts_store = accounts
        self._journal_store = journal

        self._read_target_lines(voucher_ids)
        self._loaded = True

    def _read_positions(self):
        """
        Positions over the lines wave 6 actually wrote.

        Wave 6 leaves out the payroll lines Nexora already recorded and reduces
        the cash or bank line that paid them (``payroll_overlap``). Counting
        positions over the raw source would then shift every later line of
        those vouchers by one and tick the wrong row, so the same decisions are
        applied here, through the same function. A removed detail gets no
        position and resolves as excluded; a reduced one carries its reduced
        amount, which is what the journal line holds.
        """
        from ..accounting_migrator.voucher_migrator.payroll_overlap.decisions import (
            load_decisions,
        )

        decisions = load_decisions(live=self.live, log=lambda _msg: None)
        self.cursor.execute(LINE_SQL, (self.config.COMPANY_ID_OLD,))
        by_voucher = {}
        for detail_id, voucher_id, head_id, debit, credit in self.cursor.fetchall():
            by_voucher.setdefault(int(voucher_id), []).append({
                'VoucherDetailId': int(detail_id), 'AccountHeadId': head_id,
                'DebitAmount': debit, 'CreditAmount': credit,
            })
        for voucher_id, lines in by_voucher.items():
            for position, line in enumerate(decisions.apply(voucher_id, lines), start=1):
                head_id = line['AccountHeadId']
                self._position[line['VoucherDetailId']] = (voucher_id, position)
                self._source[line['VoucherDetailId']] = (
                    int(head_id) if head_id else None,
                    raw(line['DebitAmount']), raw(line['CreditAmount']),
                )

    def _read_target_lines(self, voucher_ids):
        from accounting.models import JournalEntry, JournalLine

        wanted = set()
        for old_id in (voucher_ids or []):
            pk = self._journal_store.get(JOURNAL_ENTITY, old_id)
            if pk and not is_pending(pk):
                self._entries[str(old_id)] = str(pk)
                wanted.add(pk)

        if not wanted:
            return

        self._entry_status = {
            str(pk): status for pk, status in
            JournalEntry.objects.filter(pk__in=wanted).values_list('id', 'status')
        }
        for line in JournalLine.objects.filter(entry_id__in=wanted).values(
                'id', 'entry_id', 'line_no', 'account_id', 'debit', 'credit'):
            self._lines[(str(line['entry_id']), line['line_no'])] = line

    # --------------------------------------------------------------- resolve

    def resolve(self, detail_id, *, require_posted=True):
        """
        The ``JournalLine`` pk for one voucher detail, or ``Unresolved``.

        Returns ``(journal_line_pk, account_pk)`` so the caller can compare the
        account against the bank account's ledger without a second query.
        """
        detail_id = int(detail_id)
        placed = self._position.get(detail_id)
        if placed is None:
            # The detail exists but wave 6 excluded it — deactivated or
            # zero-amount. There is no journal line to tick.
            raise Unresolved(
                'voucher line was excluded from the general ledger '
                '(deactivated or zero-amount), so no journal line exists',
                detail_id=detail_id,
            )
        voucher_id, line_no = placed

        entry_pk = self._entries.get(str(voucher_id))
        if not entry_pk:
            raise Unresolved('voucher was not migrated to a journal entry',
                             voucher_id=voucher_id, detail_id=detail_id)

        status = self._entry_status.get(entry_pk)
        if require_posted and status not in POSTED_STATUSES:
            raise Unresolved(
                f'journal entry is {status}, not posted — a line that is not in '
                'the books cannot have cleared the bank',
                voucher_id=voucher_id, detail_id=detail_id, status=status,
            )

        line = self._lines.get((entry_pk, line_no))
        if line is None:
            raise Unresolved('no journal line at the reconstructed position',
                             voucher_id=voucher_id, detail_id=detail_id,
                             line_no=line_no)

        head_id, debit, credit = self._source[detail_id]
        expected_account = (
            self._accounts_store.get(ACCOUNTS_ENTITY, head_id) if head_id else None
        )
        if not expected_account or is_pending(expected_account):
            raise Unresolved('voucher line account was not migrated',
                             detail_id=detail_id, head_id=head_id)
        if str(line['account_id']) != str(expected_account):
            raise Unresolved(
                'reconstructed journal line is on a different account than the '
                'voucher line — the position bridge cannot be trusted here',
                detail_id=detail_id, line_no=line_no,
                head_id=head_id, found_account=str(line['account_id']),
            )

        if not _same(line['debit'], debit) or not _same(line['credit'], credit):
            raise Unresolved(
                'reconstructed journal line carries a different amount than the '
                'voucher line',
                detail_id=detail_id, line_no=line_no,
                found=f"{line['debit']}/{line['credit']}",
                source=f"{debit}/{credit}",
            )

        return str(line['id']), str(line['account_id'])


def _same(target_value, source_value):
    """
    Amount comparison that survives KGeCom's float columns.

    ``VoucherDetail.DebitAmount`` is a float, so a value stored as 3 023.94
    reads back as ``3023.9399999999987``. Wave 6 quantised it to three places on
    the way in. Comparing that raw float against the stored Decimal reports a
    mismatch on a row that matches perfectly — one of the 1 729 does exactly
    this — so both sides are quantised the way wave 6 quantised before storing.
    """
    return money(target_value or 0) == money(source_value or 0)
