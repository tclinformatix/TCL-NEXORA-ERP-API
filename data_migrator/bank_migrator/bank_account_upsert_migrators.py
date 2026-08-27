"""
Wave 5b — dbo.BankBranch → BankBranch **and** BankAccount.

The old table is misnamed. It carries the branch (``Name``, ``Street``,
``City``, ``ZIPCode``) *and* the account on it (``AccountNumber``,
``AccountName``, ``AccountTypeId``, ``AccountHeadId``), so each of the 33 rows
becomes one Nexora ``BankBranch`` plus one ``BankAccount`` pointing at it.

Two constraints shape this:

* ``BankBranch`` enforces ``unique_together (bank, branch_code)`` and the old
  ``Name`` is blank on 5 rows, so the code is derived from the old id
  (``BB-11``) — deterministic, unique, and usable as the re-attach key.
* ``BankAccount.save()`` calls ``validate()``, which **requires** a tagged
  ASSET ledger account. 27 rows carry an ``AccountHeadId``; the other 6 are
  served by accounts that ``BankFoundation`` creates first.
"""
from ..base.mapping_store import MappingStore, is_pending
from ..base.upsert_migrator import SkipRow, UpsertMigrator

ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'

#: Old ``AccountType`` free text → Nexora's ACCOUNT_TYPE_CHOICES.
#: All 9 distinct source values are covered.
ACCOUNT_TYPE_BY_NAME = {
    'current account': 'current_account',
    'current account (jv)': 'current_account',
    'checking account': 'checking_account',
    'saving account': 'savings_account',
    'savings account': 'savings_account',
    'salary account': 'salary_account',
    'fdr': 'fdr_account',
    'merchant': 'merchant_account',
    'awca': 'awca',
    'snd': 'snd',
}


def branch_code_for(old_branch_id):
    return f"BB-{int(old_branch_id)}"


def account_marker(old_branch_id):
    return f"[kgecom:bankbranch:{int(old_branch_id)}]"


class _BranchSourceMixin:
    """Both passes read the same 33 rows."""

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['bank_account']  # 'BankBranch'
        self.cursor.execute(
            f"SELECT BankBranchId, BankId, Name, AccountNumber, AccountName, "
            f"AccountTypeId, AccountType, Street, City, ZIPCode, AccountHeadId, "
            f"IsActive, CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY BankBranchId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['BankBranchId'])

    def resolve_bank(self, row):
        old_bank_id = row.get('BankId')
        bank_pk = self.store.get('banks', old_bank_id) if old_bank_id else None
        if not bank_pk:
            raise SkipRow('bank not migrated',
                          bank_id=old_bank_id, branch_id=row['BankBranchId'])
        if is_pending(bank_pk):
            return None
        from accounting.bank_management.models import Bank
        bank = Bank.objects.filter(pk=bank_pk).first()
        if bank is None:
            raise SkipRow('bank missing from target', bank_pk=bank_pk)
        return bank

    @staticmethod
    def _address(row):
        parts = [
            (row.get('Street') or '').strip(),
            (row.get('City') or '').strip(),
            (row.get('ZIPCode') or '').strip(),
        ]
        return ', '.join(p for p in parts if p)


class BankBranchUpsertMigrator(_BranchSourceMixin, UpsertMigrator):
    module = 'bank'
    entity = 'bank_branches'
    update_exclude = ('created_at', 'branch_code', 'bank')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.bank_management.models import BankBranch
        self.model = BankBranch

    def build_payload(self, row):
        bank = self.resolve_bank(row)
        old_id = int(row['BankBranchId'])
        # Name is blank on 5 rows; the account name is the best available label,
        # and the id is the last resort so the field is never empty.
        name = (
            (row.get('Name') or '').strip()
            or (row.get('AccountName') or '').strip()
            or f"Branch {old_id}"
        )
        return {
            'bank': bank,
            'branch_name': name[:150],
            'address': self._address(row),
            'is_active': bool(row.get('IsActive')),
        }

    def locate(self, row, payload):
        bank = payload.get('bank')
        if bank is None:
            return None
        return self.model.objects.filter(
            bank=bank, branch_code=branch_code_for(row['BankBranchId']),
        ).first()

    def create(self, row, payload):
        return self.model.objects.create(
            branch_code=branch_code_for(row['BankBranchId']), **payload
        )

    def extra_for(self, row, obj, payload):
        return {
            'branch_uuid': str(obj.pk),
            'branch_code': obj.branch_code,
            'branch_name': obj.branch_name,
        }


class BankAccountUpsertMigrator(_BranchSourceMixin, UpsertMigrator):
    module = 'bank'
    entity = 'bank_accounts'
    update_exclude = ('created_at', 'created_by', 'company', 'bank', 'branch')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, resolver=None, gl_accounts=None, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.bank_management.models import BankAccount
        self.model = BankAccount
        self.resolver = resolver
        #: old BankBranchId -> Account, for the 6 the old system never tagged
        self.gl_accounts = gl_accounts or {}
        self._company = None
        self._accounts = None
        self._currency = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def accounts(self):
        if self._accounts is None:
            self._accounts = MappingStore(ACCOUNTS_MODULE)
            self._accounts.load(ACCOUNTS_ENTITY)
        return self._accounts

    @property
    def currency(self):
        if self._currency is None:
            from accounting.models import Currency
            self._currency = Currency.objects.filter(
                company=self.company, code='BDT'
            ).first() or Currency.objects.filter(company=self.company).first()
        return self._currency

    def resolve_ledger_account(self, row):
        """The tagged ASSET account. Required — ``BankAccount.validate()``
        rejects the row without one."""
        old_head = row.get('AccountHeadId')
        if old_head and int(old_head) > 0:
            pk = self.accounts.get(ACCOUNTS_ENTITY, int(old_head))
            if pk and not is_pending(pk):
                from accounting.models import Account
                account = Account.objects.filter(pk=pk).first()
                if account is not None:
                    return account
            self.warn(row, 'bank GL head did not resolve',
                      branch_id=row['BankBranchId'], head_id=old_head)
        return self.gl_accounts.get(int(row['BankBranchId']))

    def build_payload(self, row):
        bank = self.resolve_bank(row)
        old_id = int(row['BankBranchId'])

        branch = None
        branch_pk = self.store.get('bank_branches', old_id)
        if branch_pk and not is_pending(branch_pk):
            from accounting.bank_management.models import BankBranch
            branch = BankBranch.objects.filter(pk=branch_pk).first()

        ledger_account = self.resolve_ledger_account(row)
        if ledger_account is None and not self.dry_run:
            raise SkipRow(
                'no ASSET ledger account could be tagged, which BankAccount requires',
                branch_id=old_id, head_id=row.get('AccountHeadId'),
            )
        if ledger_account is not None and ledger_account.account_type != 'ASSET':
            raise SkipRow('tagged ledger account is not an ASSET account',
                          branch_id=old_id, account=ledger_account.code)

        number = (row.get('AccountNumber') or '').strip()
        if not number:
            raise SkipRow('bank account has no account number', branch_id=old_id)

        is_active = bool(row.get('IsActive'))
        created_by = None
        if self.resolver is not None:
            created_by = self.resolver.resolve(row.get('CreatedBy'), required=True)

        return {
            'bank': bank,
            'company': self.company,
            'branch': branch,
            'tagged_ledger_account': ledger_account,
            'currency': self.currency,
            # save() overwrites this from the branch when one is linked.
            'branch_name': (
                (row.get('Name') or '').strip() or f"Branch {old_id}"
            )[:100],
            'account_number': number[:35],
            'account_name': (row.get('AccountName') or '').strip()[:150],
            'account_type': self._account_type(row),
            'address': (row.get('Street') or '').strip(),
            'city': (row.get('City') or '').strip()[:50],
            'zip_code': (row.get('ZIPCode') or '').strip()[:50],
            # DORMANT rather than CLOSED: the old flag says 'not in use', not
            # 'closed by the bank', and CLOSED would imply a closing date.
            'status': 'ACTIVE' if is_active else 'DORMANT',
            'is_active': is_active,
            'created_by': created_by,
        }

    def _account_type(self, row):
        raw = (row.get('AccountType') or '').strip().lower()
        mapped = ACCOUNT_TYPE_BY_NAME.get(raw)
        if mapped:
            return mapped
        if raw:
            self.warn(row, 'unmapped bank account type — defaulted to current_account',
                      branch_id=row['BankBranchId'], account_type=row.get('AccountType'))
        return 'current_account'

    def locate(self, row, payload):
        """
        Marker only.

        An earlier version fell back to matching on ``(bank, account_number)``
        and merged old branches 10, 21 and 41 — all three carry account number
        ``110311100000479`` — into a single BankAccount, losing two accounts and
        mis-pointing their cheque books. Account numbers are not unique in this
        source and Nexora places no constraint on them, so only the provenance
        marker identifies a migrated row. This is the same trap that merged 50
        accounts in wave 1.
        """
        return self.model.objects.filter(
            company=self.company,
            address__contains=account_marker(row['BankBranchId']),
        ).first()

    def create(self, row, payload):
        if payload.get('created_by') is None:
            raise SkipRow('no author resolved and created_by is required',
                          branch_id=row['BankBranchId'])
        payload = dict(payload)
        # address is the only free-text field on BankAccount, so it carries the
        # provenance marker that locate() re-attaches on.
        marker = account_marker(row['BankBranchId'])
        payload['address'] = f"{payload['address']} {marker}".strip()[:2000]
        return self.model.objects.create(**payload)

    def apply_update(self, obj, payload, changed):
        # The address carries the provenance marker locate() needs; an update
        # must never drop it.
        if 'address' in changed:
            marker = marker_in(obj.address)
            if marker and marker not in (payload.get('address') or ''):
                payload = dict(payload)
                payload['address'] = f"{payload['address']} {marker}".strip()[:2000]
        return super().apply_update(obj, payload, changed)

    def extra_for(self, row, obj, payload):
        account = payload.get('tagged_ledger_account')
        return {
            'bank_account_uuid': str(obj.pk),
            'account_number': obj.account_number,
            'account_type': obj.account_type,
            'ledger_account_uuid': str(account.pk) if account else None,
            'ledger_account_code': account.code if account else None,
            'old_head_gl_id': int(row.get('AccountHeadId') or 0) or None,
        }


def marker_in(text):
    """The `[kgecom:bankbranch:<id>]` token already stored on a row, or None."""
    for token in (text or '').split():
        if token.startswith('[kgecom:bankbranch:') and token.endswith(']'):
            return token
    return None
