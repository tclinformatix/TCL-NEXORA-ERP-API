"""
Wave 12 — ``dbo.BankReconciliation`` → ``ReconciledLine``.

The source is not a bank statement. It is one flag per voucher line: *this
payment cleared the bank, on this date*. KGeCom has no statement table at all —
``BankReconciliation_OpeningBalance`` exists and holds zero rows — so there is
no opening balance, no closing balance and no bank-side description anywhere in
the schema.

Nexora's ``ReconciledLine`` was built for precisely that. From its own
docstring: *"the unit of classic 'tick & bash' manual reconciliation. It needs
NO imported statement, so a user can reconcile straight from the cash book by
stamping a bank-pass date."* So this wave writes ``ReconciledLine`` rows and
nothing else — no ``BankStatement``, no ``BankStatementLine``. Synthesising
those would mean inventing an opening and closing balance the bank never gave
us and presenting the result as a statement.

Writes go through ``ReconciliationService.reconcile_vouchers``, which attaches
the open manual reconciliation, refuses a line that is not on the bank
account's own ledger account, and creates the row with ``get_or_create``.
"""
from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator, as_aware
from .journal_line_bridge import JournalLineBridge, Unresolved

BANK_MODULE = 'bank'
BANK_ACCOUNTS_ENTITY = 'bank_accounts'
ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'


class ReconciledLineUpsertMigrator(UpsertMigrator):
    """One ``ReconciledLine`` per ticked voucher line."""

    module = 'bank_reconciliation'
    entity = 'reconciled_lines'
    # ``reconciled_at`` is auto_now_add and back-dated by hand after creation
    # (see ``_stamp_history``); diffing it would fight that write every run.
    # ``journal_line`` and ``bank_account`` are the row's identity — a change
    # there is a different reconciliation, not an edit to this one.
    update_exclude = ('reconciled_at', 'journal_line_id', 'bank_account',
                      '_reconciled_at')
    # VoucherDate rides on the row only so the pre-voucher warning can be raised
    # without a second query; it is not a property of the reconciliation and
    # must not make one look changed.
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedBy', 'CreateDate',
                    'VoucherDate')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.bank_reconciliation.models import ReconciledLine

        self.model = ReconciledLine
        self.resolver = resolver
        self.bridge = JournalLineBridge(self.cursor, self.config, live=not self.dry_run)
        self._bank_store = MappingStore(BANK_MODULE)
        self._accounts_store = MappingStore(ACCOUNTS_MODULE)
        #: old BankAccountHeadId -> BankAccount instance
        self._bank_accounts = {}
        self._service = None
        #: BankAccount pks that at least one resolvable row lands on, so a dry
        #: run can report how many reconciliation headers it would open.
        self._touched_accounts: set = set()
        self.header_stats = {'reconciliations': 0}

    # ---------------------------------------------------------------- source

    def fetch_source(self):
        self.cursor.execute(
            "SELECT br.BankReconciliationId, br.BankAccountHeadId, br.VoucherId, "
            "br.VoucherDetailId, br.BankPassDate, br.IsReconciled, br.ReconciledBy, "
            "br.ReconciledDate, br.Remarks, br.CreatedBy, br.CreateDate, "
            "br.ModifiedBy, br.ModifiedDate, br.IsActive, v.VoucherDate, v.VoucherNo "
            "FROM dbo.BankReconciliation br "
            "LEFT JOIN dbo.Voucher v ON v.VoucherId = br.VoucherId "
            "WHERE br.CompanyId = ? "
            "ORDER BY br.BankReconciliationId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        rows = [dict(zip(columns, row)) for row in self.cursor.fetchall()]

        # One query for the whole target side rather than 1 729 lookups. The
        # bridge holds the old cursor, so it has to finish before any other
        # query runs on it.
        self.bridge.load({int(r['VoucherId']) for r in rows})
        self._load_bank_accounts()
        return rows

    def source_pk(self, row):
        return int(row['BankReconciliationId'])

    # ----------------------------------------------------------- bank bridge

    def _load_bank_accounts(self):
        """
        ``BankAccountHeadId`` → ``BankAccount``, by two independent routes that
        have to agree.

        The head is the *ledger account* the bank account is tagged to, not the
        bank account. ``dbo.BankBranch`` — misnamed, it holds the account —
        carries the same ``AccountHeadId``, so wave 5's ``bank_accounts``
        mapping gets there from the branch id. Wave 1's ``accounts`` mapping
        gets to the ``Account`` directly. If the ``BankAccount`` those two
        produce is not tagged to that ``Account``, the head is ambiguous and
        every row on it is skipped rather than guessed at.
        """
        from accounting.bank_management.models import BankAccount

        table = self.config.OLD_DB_TABLES['bank_account']  # 'BankBranch'
        self.cursor.execute(
            f"SELECT BankBranchId, AccountHeadId FROM {table} "
            f"WHERE CompanyId = ? AND AccountHeadId IS NOT NULL",
            (self.config.COMPANY_ID_OLD,),
        )
        head_to_branch = {int(head): int(branch)
                          for branch, head in self.cursor.fetchall()}

        self._bank_store.load(BANK_ACCOUNTS_ENTITY)
        self._accounts_store.load(ACCOUNTS_ENTITY)
        self._head_to_branch = head_to_branch
        self._mismatched_heads = {}

        wanted = {}
        for head, branch in head_to_branch.items():
            pk = self._bank_store.get(BANK_ACCOUNTS_ENTITY, branch)
            if pk and not is_pending(pk):
                wanted[head] = pk

        accounts = {
            str(a.pk): a for a in
            BankAccount.objects.filter(pk__in=set(wanted.values()))
            .select_related('bank', 'tagged_ledger_account')
        }
        for head, pk in wanted.items():
            account = accounts.get(str(pk))
            if account is None:
                continue
            expected = self._accounts_store.get(ACCOUNTS_ENTITY, head)
            if not expected or is_pending(expected):
                continue
            if str(account.tagged_ledger_account_id) != str(expected):
                self._mismatched_heads[head] = (
                    str(account.tagged_ledger_account_id), str(expected))
                continue
            self._bank_accounts[head] = account

    def resolve_bank_account(self, row):
        head = int(row['BankAccountHeadId'])
        account = self._bank_accounts.get(head)
        if account is not None:
            return account
        if head in self._mismatched_heads:
            found, expected = self._mismatched_heads[head]
            raise SkipRow(
                'bank account is tagged to a different ledger account than the '
                'reconciliation names — the account bridge is ambiguous here',
                head_id=head, tagged=found, expected=expected)
        if head not in self._head_to_branch:
            raise SkipRow('no bank account in KGeCom carries this GL head',
                          head_id=head)
        raise SkipRow('bank account was not migrated', head_id=head,
                      branch_id=self._head_to_branch[head])

    # --------------------------------------------------------------- payload

    def build_payload(self, row):
        from accounting.bank_reconciliation.models import ReconcileSource

        if not row.get('IsActive'):
            raise SkipRow('reconciliation is deactivated in KGeCom')
        if not row.get('IsReconciled'):
            raise SkipRow('row is not marked reconciled in KGeCom')

        bank_account = self.resolve_bank_account(row)

        try:
            journal_line_pk, account_pk = self.bridge.resolve(row['VoucherDetailId'])
        except Unresolved as exc:
            raise SkipRow(exc.reason, **exc.detail)

        # Fourth check on the reconstructed line: it must sit on this bank
        # account's own ledger. The service checks this too and raises; catching
        # it here turns a crash into a recorded skip.
        if str(account_pk) != str(bank_account.tagged_ledger_account_id):
            raise SkipRow(
                'the voucher line is not on this bank account\'s ledger account',
                head_id=row['BankAccountHeadId'], line_account=str(account_pk),
                bank_ledger=str(bank_account.tagged_ledger_account_id))

        pass_date = row.get('BankPassDate')
        if pass_date is None:
            raise SkipRow('no bank pass date recorded')
        pass_date = pass_date.date() if hasattr(pass_date, 'date') else pass_date

        self._warn_if_cleared_before_voucher(row, pass_date)
        self._touched_accounts.add(str(bank_account.pk))

        return {
            'bank_account': bank_account,
            'journal_line_id': journal_line_pk,
            'bank_pass_date': pass_date,
            'source': ReconcileSource.MANUAL,
            'reconciled_by': self._reconciler(row),
            # Private: consumed by create/apply_update, not model fields.
            '_reconciled_at': as_aware(row.get('ReconciledDate')),
        }

    def _warn_if_cleared_before_voucher(self, row, pass_date):
        """
        44 rows carry a pass date earlier than the voucher's own date.

        Migrated as-is with the real date — the same call wave 11 made on
        future-dated receipts — but flagged, because a bank cannot clear a
        payment that had not been written yet and someone should look.
        """
        voucher_date = row.get('VoucherDate')
        if voucher_date is None:
            return
        voucher_date = (voucher_date.date() if hasattr(voucher_date, 'date')
                        else voucher_date)
        if pass_date < voucher_date:
            self.warn(row, 'bank cleared the line before the voucher was dated',
                      voucher_no=row.get('VoucherNo'),
                      bank_pass_date=str(pass_date), voucher_date=str(voucher_date))

    def _reconciler(self, row):
        if self.resolver is None:
            return None
        return self.resolver.resolve(row.get('ReconciledBy') or row.get('CreatedBy'))

    # ------------------------------------------------------- create / update

    def locate(self, row, payload):
        """
        ``ReconciledLine.journal_line`` is a OneToOneField, so the GL line is a
        natural key: at most one tick can exist per line. Finding it that way is
        what stops a lost mapping table from raising IntegrityError on re-run.
        """
        return self.model.objects.filter(
            journal_line_id=payload['journal_line_id']).first()

    def create(self, row, payload):
        """
        Written through ``ReconciliationService.reconcile_vouchers`` — instruction
        2 forbids raw inserts, and the service is already request-free.

        It does three things this migrator would otherwise have to duplicate:
        attaches the open manual ``Reconciliation``, re-checks that the line is
        on the bank account's ledger, and creates the row with ``get_or_create``.
        """
        service = self._get_service()
        bank_account = payload['bank_account']
        service.reconcile_vouchers(
            str(bank_account.pk),
            [{'journal_line': payload['journal_line_id'],
              'bank_pass_date': payload['bank_pass_date']}],
            employee=payload['reconciled_by'],
        )
        obj = self.model.objects.get(journal_line_id=payload['journal_line_id'])
        self._stamp_history(obj, payload)
        return obj

    def apply_update(self, obj, payload, changed):
        for field in changed:
            setattr(obj, field, payload[field])
        obj.save(update_fields=sorted(changed))
        self._stamp_history(obj, payload)
        return obj

    def _stamp_history(self, obj, payload):
        """
        Two things the service cannot do, and one it does incompletely.

        ``_mark_cleared`` sets ``reconciled_by`` only in the ``defaults`` of its
        ``get_or_create``, so a row whose reconciler changed in KGeCom would keep
        the old one forever. And ``reconciled_at`` is ``auto_now_add``, which
        stamps the migration's own clock onto 2025 history. Both are corrected
        with a queryset ``update()``, which is also the only way to write an
        auto_now_add column. Same countermeasure waves 6-11 use for
        ``created_at``.
        """
        stamped = payload.get('_reconciled_at')
        fields = {}
        if stamped is not None:
            fields['reconciled_at'] = stamped
        employee = payload.get('reconciled_by')
        if employee is not None:
            fields['reconciled_by'] = employee
        if fields:
            self.model.objects.filter(pk=obj.pk).update(**fields)
            for key, value in fields.items():
                setattr(obj, key, value)

    def _get_service(self):
        if self._service is None:
            from accounting.bank_reconciliation.utils.reconciliation_service import (
                ReconciliationService)
            self._service = ReconciliationService()
        return self._service

    # ------------------------------------------------------------- reporting

    def post_migrate(self):
        """Report the reconciliation headers the service opened along the way."""
        from accounting.bank_reconciliation.models import Reconciliation

        existing = set(
            str(pk) for pk in Reconciliation.objects.filter(
                statement__isnull=True,
                bank_account__in=[a.pk for a in self._bank_accounts.values()],
            ).values_list('bank_account_id', flat=True)
        )
        if not self.dry_run:
            self.header_stats['reconciliations'] = len(existing)
            return
        # A dry run creates nothing, so it reports the headers that would exist
        # afterwards: the ones already open, plus one per bank account carrying a
        # resolvable row that has none yet. Reporting 0 because nothing was
        # written is the wave 11 defect — a dry run silent about what the live
        # run will build. Note the unchanged-hash fast path skips build_payload,
        # so on an already-migrated module `_touched_accounts` is empty and the
        # count comes entirely from what is already there, which is correct.
        self.header_stats['reconciliations'] = len(existing | self._touched_accounts)
