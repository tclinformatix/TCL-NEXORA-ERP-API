"""
Wave 5d — Erp.ChequeRegister → cheque_management.Cheque.

2,522 cheques. Nexora's ``Cheque`` requires ``project``, ``cost_center``,
``account``, ``journal_type`` and ``bank_account`` — all NOT NULL — plus a
``clearing_date``. The old register does not fill all of them, so each gap has
an explicit, recorded rule (see ``08_WAVE5_BANK_TREASURY.md``).

**The payee.** ``AccountHeadId`` is null on every row; the payee's GL account is
in ``SupplierId``, which holds a ``HeadGL.Id`` rather than a vendor id. Wave 4
recorded each vendor's ``old_head_gl_id``, so that column reverses back to the
vendor and therefore to its ``SubsidiaryEntity`` — which is how the subsidiary
tag gets populated for the 912 vendor-payee cheques. Non-vendor payees (cash,
salary, loans) are direct account postings and carry no tag.
"""
from decimal import Decimal

from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator

ACCOUNTS_MODULE = 'accounting_foundation'
PROJECT_MODULE = 'project_cost_center'
SUPPLIER_MODULE = 'supplier'

#: Old AccCode of the Suspense Account, used when the register records no payee
#: head at all. It already exists in the migrated COA.
SUSPENSE_ACC_CODE = '2501001001002'

#: A cheque is a bank payment; BPV is also the dominant real VoucherTypeId.
DEFAULT_JOURNAL_CODE = 'BPV'


class ChequeUpsertMigrator(UpsertMigrator):
    module = 'bank'
    entity = 'cheques'
    update_exclude = ('created_at', 'company', 'cheque_leaf')
    hash_exclude = ('ModifiedOn', 'ModifiedBy', 'CreatedOn', 'CreatedBy',
                    'PrintCount', 'HasPDF')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.cheque_management.models import Cheque
        self.model = Cheque
        self._company = None
        self._accounts = None
        self._projects = None
        self._vendors = None
        self._head_to_entity = None
        self._suspense = None
        self._default_journal = None
        #: (cheque_book pk, numeric number) already claimed this run
        self._claimed_leaves: set = set()

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    # ------------------------------------------------------- cross-module maps

    @property
    def accounts(self):
        if self._accounts is None:
            self._accounts = MappingStore(ACCOUNTS_MODULE)
            self._accounts.load('accounts', 'journals')
        return self._accounts

    @property
    def projects(self):
        if self._projects is None:
            self._projects = MappingStore(PROJECT_MODULE)
            self._projects.load('projects', 'cost_centers')
        return self._projects

    @property
    def head_to_subsidiary(self):
        """
        Old ``HeadGL.Id`` → that vendor's ``SubsidiaryEntity``.

        Built from wave 4's mapping extras, which recorded both the vendor's
        ``old_head_gl_id`` and the ``subsidiary_entity_uuid`` the post-save
        signal produced. This is the join that makes supplier tagging possible.
        """
        if self._head_to_entity is None:
            from accounting.subsidiary_ledger_management.models import SubsidiaryEntity

            vendors = MappingStore(SUPPLIER_MODULE)
            vendors.load('vendors')
            by_head = {}
            for extra in vendors.as_extra_dict('vendors').values():
                head_id = extra.get('old_head_gl_id')
                entity_id = extra.get('subsidiary_entity_uuid')
                if head_id and entity_id:
                    by_head[int(head_id)] = entity_id
            entities = {
                str(e.pk): e
                for e in SubsidiaryEntity.objects.filter(pk__in=set(by_head.values()))
            }
            self._head_to_entity = {
                head: entities[eid] for head, eid in by_head.items() if eid in entities
            }
        return self._head_to_entity

    @property
    def suspense_account(self):
        if self._suspense is None:
            from accounting.models import Account
            self._suspense = Account.objects.filter(
                company=self.company,
                description__contains=f"KGeCom {SUSPENSE_ACC_CODE}",
            ).first()
        return self._suspense

    @property
    def default_journal(self):
        if self._default_journal is None:
            from accounting.models import Journal
            self._default_journal = Journal.objects.filter(
                company=self.company, code=DEFAULT_JOURNAL_CODE,
            ).first()
        return self._default_journal

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['cheque_register']
        self.cursor.execute(
            f"SELECT ChequeRegisterId, RequisitionMasterId, ProjectId, SupplierId, "
            f"ChequeBookId, BankAccountInfoId, PayTo, IssueDate, ChequeDate, ChequeNo, "
            f"Amount, ClearingDate, Remarks, IsSigned, IsActive, IsCanceled, "
            f"CancelReason, PrintCount, HasPDF, VoucherTypeId, "
            f"CreatedBy, CreatedOn, ModifiedBy, ModifiedOn "
            f"FROM {table} ORDER BY ChequeRegisterId"
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['ChequeRegisterId'])

    # ------------------------------------------------------------- resolution

    def _from_store(self, store, entity, old_id, model_path):
        if not old_id:
            return None
        pk = store.get(entity, int(old_id))
        if not pk or is_pending(pk):
            return None
        module_name, _, class_name = model_path.rpartition('.')
        from importlib import import_module
        model = getattr(import_module(module_name), class_name)
        return model.objects.filter(pk=pk).first()

    def resolve_bank_account(self, row):
        """The register's own account first, then the cheque book's — 30 rows
        have neither and are skipped."""
        from accounting.bank_management.models import BankAccount

        account = self._from_store(
            self.store, 'bank_accounts', row.get('BankAccountInfoId'),
            'accounting.bank_management.models.BankAccount',
        )
        if account is not None:
            return account

        book_extra = self.store.get_extra('cheque_books', row.get('ChequeBookId') or 0)
        old_account_id = book_extra.get('old_bank_account_info_id')
        if old_account_id:
            account = self._from_store(
                self.store, 'bank_accounts', old_account_id,
                'accounting.bank_management.models.BankAccount',
            )
        return account

    def resolve_payee(self, row):
        """``(account, subsidiary_entity)`` for the cheque's payee."""
        from accounting.models import Account

        head_id = row.get('SupplierId')
        head_id = int(head_id) if head_id else 0

        account = None
        if head_id:
            pk = self.accounts.get('accounts', head_id)
            if pk and not is_pending(pk):
                account = Account.objects.filter(pk=pk).first()

        entity = self.head_to_subsidiary.get(head_id) if head_id else None

        if account is None:
            account = self.suspense_account
            self.warn(row, 'no payee account in the source — posted to Suspense Account',
                      cheque_id=row['ChequeRegisterId'], supplier_id=head_id or None)
        return account, entity

    def resolve_journal(self, row):
        from accounting.models import Journal

        old_type = row.get('VoucherTypeId')
        if old_type and int(old_type) > 0:
            pk = self.accounts.get('journals', int(old_type))
            if pk and not is_pending(pk):
                journal = Journal.objects.filter(pk=pk).first()
                if journal is not None:
                    return journal
        self.warn(row, 'no voucher type in the source — defaulted to Bank Payment Voucher',
                  cheque_id=row['ChequeRegisterId'], voucher_type_id=old_type)
        return self.default_journal

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['ChequeRegisterId'])

        bank_account = self.resolve_bank_account(row)
        if bank_account is None and not self.dry_run:
            raise SkipRow('no bank account could be resolved',
                          cheque_id=old_id,
                          bank_account_info_id=row.get('BankAccountInfoId'),
                          cheque_book_id=row.get('ChequeBookId'))

        old_project_id = row.get('ProjectId')
        project = self._from_store(
            self.projects, 'projects', old_project_id,
            'project_management.models.Project',
        )
        cost_center = self._from_store(
            self.projects, 'cost_centers', old_project_id,
            'cost_center.models.CostCenter',
        )
        # Enforced in dry run too: wave 2 is already live, so these resolve for
        # real and the 34 ProjectId=0 rows should show up before the live run,
        # not surprise us during it.
        if project is None or cost_center is None:
            raise SkipRow('project/cost centre not resolvable — both are required',
                          cheque_id=old_id, project_id=old_project_id)

        account, subsidiary_entity = self.resolve_payee(row)
        if account is None and not self.dry_run:
            raise SkipRow('no payee account and no Suspense Account to fall back on',
                          cheque_id=old_id)

        journal = self.resolve_journal(row)
        if journal is None and not self.dry_run:
            raise SkipRow('no journal could be resolved', cheque_id=old_id)

        cheque_book = self._from_store(
            self.store, 'cheque_books', row.get('ChequeBookId'),
            'accounting.cheque_management.models.ChequeBook',
        )

        cheque_date = _date(row.get('ChequeDate'))
        issue_date = _date(row.get('IssueDate')) or cheque_date
        # clearing_date is NOT NULL on the model. In the source it equals
        # ChequeDate on 2,462 of 2,522 rows, so it is carried but never used to
        # infer a CLEARED status.
        clearing_date = _date(row.get('ClearingDate')) or cheque_date

        amount = row.get('Amount') or Decimal('0')
        if amount <= 0:
            self.warn(row, 'cheque amount is zero or negative',
                      cheque_id=old_id, amount=str(amount))

        return {
            'company': self.company,
            'direction': 'ISSUED',
            'project': project,
            'cost_center': cost_center,
            'account': account,
            'subsidiary_entity': subsidiary_entity,
            'journal_type': journal,
            'bank_account': bank_account,
            'cheque_book': cheque_book,
            'cheque_number': str(row.get('ChequeNo') or '')[:50],
            'amount': amount,
            'cheque_date': cheque_date,
            'received_or_issued_date': issue_date,
            'clearing_date': clearing_date,
            'payee_name': (row.get('PayTo') or '').strip()[:200],
            'status': self._status(row),
            'is_post_dated': bool(cheque_date and issue_date and cheque_date > issue_date),
            'print_count': int(row.get('PrintCount') or 0),
            'remarks': self._remarks(row),
        }

    @staticmethod
    def _status(row):
        """
        ``IsActive = 0`` means the cheque was superseded — reissued onto a new
        number or moved to another book, with the old row deactivated. Both that
        and an explicit ``IsCanceled`` map to CANCELLED so the audit trail
        survives without the rows reading as live cheques.

        Nothing is marked CLEARED: the source's ``ClearingDate`` merely mirrors
        ``ChequeDate`` and records no real clearing event.
        """
        if row.get('IsCanceled'):
            return 'CANCELLED'
        if not row.get('IsActive'):
            return 'CANCELLED'
        return 'ISSUED'

    @staticmethod
    def _remarks(row):
        parts = []
        remark = (row.get('Remarks') or '').strip()
        if remark:
            parts.append(remark)
        reason = (row.get('CancelReason') or '').strip()
        if reason:
            parts.append(f"Cancel reason: {reason}")
        if row.get('IsSigned'):
            parts.append('Signed in KGeCom.')
        return ' | '.join(parts)[:2000]

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        """
        Mapping table only.

        There is no safe natural key: 218 cheque numbers repeat (one book reuses
        7164444 fourteen times) and 163 cheques are numbered 0. Matching on
        number would merge distinct cheques, which is the trap that merged 50
        accounts in wave 1.
        """
        return None

    def create(self, row, payload):
        payload = dict(payload)
        payload['cheque_leaf'] = self.claim_leaf(row, payload)
        return self.model.objects.create(**payload)

    # ------------------------------------------------------------------ leaves

    def claim_leaf(self, row, payload):
        """
        The book's leaf for this cheque number, if free.

        ``Cheque.cheque_leaf`` is a OneToOne, so a repeated number can only be
        held by one cheque — the first one seen keeps it and the rest are
        recorded with a warning.
        """
        from accounting.cheque_management.models import ChequeLeaf

        book = payload.get('cheque_book')
        number = row.get('ChequeNo')
        if book is None or not number:
            return None
        number = int(number)

        key = (str(book.pk), number)
        if key in self._claimed_leaves:
            self.warn(row, 'cheque number already used by another cheque in this book',
                      cheque_id=row['ChequeRegisterId'], cheque_no=number)
            return None

        leaf = ChequeLeaf.objects.filter(cheque_book=book, numeric_number=number).first()
        if leaf is None:
            self.warn(row, 'cheque number falls outside its book page range',
                      cheque_id=row['ChequeRegisterId'], cheque_no=number,
                      book=book.cheque_book_no)
            return None
        if self.model.objects.filter(cheque_leaf=leaf).exists():
            self._claimed_leaves.add(key)
            self.warn(row, 'cheque leaf already linked to a migrated cheque',
                      cheque_id=row['ChequeRegisterId'], cheque_no=number)
            return None

        status = 'VOID' if payload.get('status') == 'CANCELLED' else 'USED'
        ChequeLeaf.objects.filter(pk=leaf.pk).update(status=status)
        self._claimed_leaves.add(key)
        return leaf

    def extra_for(self, row, obj, payload):
        return {
            'cheque_id': str(obj.pk),
            'cheque_number': obj.cheque_number,
            'status': obj.status,
            'old_supplier_head_gl_id': int(row.get('SupplierId') or 0) or None,
            'subsidiary_entity_uuid': (
                str(payload['subsidiary_entity'].pk)
                if payload.get('subsidiary_entity') else None
            ),
            'account_code': payload['account'].code if payload.get('account') else None,
            'journal_code': payload['journal_type'].code if payload.get('journal_type') else None,
        }


def _date(value):
    """pyodbc hands back datetimes for SQL Server ``date`` columns too."""
    if value is None:
        return None
    return value.date() if hasattr(value, 'date') else value
