"""
Wave 5c — Erp.ChequeBook → ChequeBook, and its ~6,180 ChequeLeaf pages.

137 books. The table has no ``CompanyId``; it is scoped through
``BankAccountInfoId → BankBranch``. 134 books reach a company-2 bank account;
the other 3 point at branches 9, 14 and 15, which **do not exist** in
``BankBranch`` at all, so those books are skipped. Their 27 cheques survive —
the cheque migrator resolves a bank account from the register's own
``BankAccountInfoId`` and simply records those cheques without a book.

Leaves are generated for every page in the book's range, so Nexora can report
remaining availability. ``post_migrate`` marks a leaf ``USED`` once the cheque
pass has claimed it.
"""
from ..base.mapping_store import is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator

#: A book with more pages than this is almost certainly a data-entry error, not
#: a real cheque book; generating its leaves would write millions of rows.
MAX_REASONABLE_PAGES = 1000


class ChequeBookUpsertMigrator(UpsertMigrator):
    module = 'bank'
    entity = 'cheque_books'
    update_exclude = ('created_at', 'bank_account', 'cheque_book_no')
    hash_exclude = ('ModifiedOn', 'ModifiedBy', 'CreatedOn', 'CreatedBy', 'UsedBookPage')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.cheque_management.models import ChequeBook
        self.model = ChequeBook
        self._leaves_created = 0

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['cheque_book']
        self.cursor.execute(
            f"SELECT ChequeBookId, BankAccountInfoId, ChequeBookNo, ChequeBookName, "
            f"BookFirstPageNumber, BookLastPageNumber, TotalBookPage, UsedBookPage, "
            f"Remarks, IsActive, IsChequeBookEnd, "
            f"CreatedBy, CreatedOn, ModifiedBy, ModifiedOn "
            f"FROM {table} ORDER BY ChequeBookId"
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['ChequeBookId'])

    # ------------------------------------------------------------ page bounds

    def page_bounds(self, row):
        """
        ``(first, last)``, repaired where the source is impossible.

        Book 81 has ``BookLastPageNumber = 0`` against a first page of
        8,722,451. Nexora recomputes ``total_pages = last - first + 1`` inside
        ``save()``, so left alone it would store -8,722,450.
        """
        first = int(row.get('BookFirstPageNumber') or 0)
        last = int(row.get('BookLastPageNumber') or 0)
        total = int(row.get('TotalBookPage') or 0)

        if last < first:
            repaired = first + max(total, 1) - 1
            self.warn(row, 'cheque book last page precedes first — repaired',
                      cheque_book_id=row['ChequeBookId'],
                      first=first, last=last, total=total, repaired_last=repaired)
            last = repaired
        return first, last

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        from accounting.bank_management.models import BankAccount

        old_account_id = row.get('BankAccountInfoId')
        account_pk = self.store.get('bank_accounts', old_account_id) if old_account_id else None
        if not account_pk:
            raise SkipRow('bank account not migrated — the old branch row does not exist',
                          cheque_book_id=row['ChequeBookId'],
                          bank_account_info_id=old_account_id)
        bank_account = None
        if not is_pending(account_pk):
            bank_account = BankAccount.objects.filter(pk=account_pk).first()
            if bank_account is None:
                raise SkipRow('bank account missing from target', account_pk=account_pk)

        first, last = self.page_bounds(row)
        book_no = (row.get('ChequeBookNo') or '').strip() or f"CB-{row['ChequeBookId']}"

        ended = bool(row.get('IsChequeBookEnd')) or not bool(row.get('IsActive'))
        return {
            'bank_account': bank_account,
            'cheque_book_no': book_no[:200],
            'cheque_book_name': (row.get('ChequeBookName') or '').strip() or None,
            'first_page_number': first,
            'last_page_number': last,
            # ChequeBook.save() recomputes this; supplied so diff() sees the
            # same value the model will store rather than reporting a change.
            'total_pages': (last - first) + 1,
            'description': (row.get('Remarks') or '').strip() or None,
            'status': 'CLOSED' if ended else 'ACTIVE',
        }

    def locate(self, row, payload):
        bank_account = payload.get('bank_account')
        if bank_account is None:
            return None
        return self.model.objects.filter(
            bank_account=bank_account, cheque_book_no=payload['cheque_book_no'],
        ).first()

    def create(self, row, payload):
        book = self.model.objects.create(**payload)
        self.ensure_leaves(row, book)
        return book

    def apply_update(self, obj, payload, changed):
        book = super().apply_update(obj, payload, changed)
        self.ensure_leaves(None, book)
        return book

    # ------------------------------------------------------------------ leaves

    def ensure_leaves(self, row, book):
        """
        One ``ChequeLeaf`` per page in the book's range.

        Idempotent: only pages that do not already exist are inserted, so a
        re-run adds nothing and an extended book gains only its new pages.
        """
        from accounting.cheque_management.models import ChequeLeaf

        first, last = book.first_page_number, book.last_page_number
        span = (last - first) + 1
        if span <= 0:
            return
        if span > MAX_REASONABLE_PAGES:
            if row is not None:
                self.warn(row, 'cheque book page range too large — leaves not generated',
                          cheque_book_id=row.get('ChequeBookId'), pages=span)
            return

        existing = set(
            ChequeLeaf.objects.filter(cheque_book=book)
            .values_list('numeric_number', flat=True)
        )
        missing = [n for n in range(first, last + 1) if n not in existing]
        if not missing:
            return
        ChequeLeaf.objects.bulk_create(
            [
                ChequeLeaf(
                    cheque_book=book,
                    cheque_page_number=str(number),
                    numeric_number=number,
                    status='AVAILABLE',
                )
                for number in missing
            ],
            batch_size=1000,
        )
        self._leaves_created += len(missing)

    def post_migrate(self):
        if self._leaves_created:
            self.log(f"[{self.module}.{self.entity}]   generated {self._leaves_created} cheque leaves")
        self.stats['cheque_leaves_created'] = self._leaves_created

    def extra_for(self, row, obj, payload):
        return {
            'cheque_book_uuid': str(obj.pk),
            'cheque_book_no': obj.cheque_book_no,
            'first_page': obj.first_page_number,
            'last_page': obj.last_page_number,
            'old_bank_account_info_id': int(row.get('BankAccountInfoId') or 0) or None,
        }
