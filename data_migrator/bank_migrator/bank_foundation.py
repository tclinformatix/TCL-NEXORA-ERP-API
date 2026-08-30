"""
Wave 5 foundation — the two things that must exist before bank accounts and
cheques can be written.

**1. GL accounts for the 6 unmapped bank accounts.** ``BankAccount.save()``
calls ``validate()``, which hard-requires a tagged **ASSET** ledger account.
Six of the 33 old rows have ``AccountHeadId = 0``, and they carry 19 cheque
books and 162 cheques between them. All 27 mapped accounts hang off one parent —
``Cash at Bank`` (old HeadGL ``50625214``) — so the missing ones are created
there rather than somewhere invented.

**2. Sub-ledger policies.** ``AccountSubLedgerPolicy`` was completely empty, so
Nexora's subsidiary-ledger architecture was modelled but never configured: no
account offered or validated a party tag. This seeds ``allow_supplier`` on the
AP control account and on every vendor leaf account, at ``OPTIONAL`` strictness
so migrated history can never fail validation for want of a tag.
"""
from ..base.mapping_store import MappingStore, is_pending

#: Old HeadGL id of 'Cash at Bank', the shared parent of all 27 mapped bank heads.
BANK_PARENT_OLD_ID = 50625214

#: Old HeadGL id of 'General Accounts Payable' — parent of the 330 vendor leaves.
AP_CONTROL_OLD_ID = 50625261

#: Old HeadGL id of the parent the 3 customer-typed vendors hang under.
AR_CONTROL_OLD_ID = 50625476

ACCOUNTS_MODULE = 'accounting_foundation'
ACCOUNTS_ENTITY = 'accounts'
SUPPLIER_MODULE = 'supplier'
SUPPLIER_ENTITY = 'vendors'


def _marker(old_branch_id):
    return f"[kgecom:bankbranch:{old_branch_id}]"


class BankFoundation:
    """Not an UpsertMigrator — it creates target-side scaffolding rather than
    mirroring source rows, so it reports its own counts."""

    def __init__(self, cursor, config, *, store, dry_run=False, stdout=None):
        self.cursor = cursor
        self.config = config
        self.store = store
        self.dry_run = dry_run
        self._stdout = stdout
        self._company = None
        self._accounts = None
        self.stats = {
            'gl_accounts_created': 0,
            'subledger_policies_created': 0,
            'subledger_policies_updated': 0,
        }

    def log(self, message):
        (self._stdout.write if self._stdout else print)(message)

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

    def account_for(self, old_head_id):
        if not old_head_id:
            return None
        pk = self.accounts.get(ACCOUNTS_ENTITY, int(old_head_id))
        if not pk or is_pending(pk):
            return None
        from accounting.models import Account
        return Account.objects.filter(pk=pk).first()

    # ------------------------------------------------------- 1. GL accounts

    def unmapped_branches(self):
        table = self.config.OLD_DB_TABLES['bank_account']
        self.cursor.execute(
            f"SELECT BankBranchId, BankId, Name, AccountNumber, AccountName, IsActive "
            f"FROM {table} WHERE CompanyId = ? AND (AccountHeadId IS NULL OR AccountHeadId = 0) "
            f"ORDER BY BankBranchId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def ensure_gl_accounts(self):
        """
        One ASSET account per unmapped bank account, under ``Cash at Bank``.

        Returns ``{old BankBranchId: Account}`` so the bank-account migrator can
        tag them. The mapping is recorded under its own entity so a re-run
        re-attaches instead of creating a second set.
        """
        from accounting.models import Account

        parent = self.account_for(BANK_PARENT_OLD_ID)
        created = {}
        rows = self.unmapped_branches()
        if not rows:
            return created

        if parent is None:
            self.log("  ! 'Cash at Bank' parent not found — cannot create bank GL accounts")
            return created

        self.store.load('bank_gl_accounts')
        for row in rows:
            old_id = int(row['BankBranchId'])
            existing_pk = self.store.get('bank_gl_accounts', old_id)
            account = None
            if existing_pk and not is_pending(existing_pk):
                account = Account.objects.filter(pk=existing_pk).first()
            if account is None:
                account = Account.objects.filter(
                    company=self.company, description__contains=_marker(old_id),
                ).first()

            if account is None:
                if self.dry_run:
                    self.store.record('bank_gl_accounts', old_id, '')
                    self.stats['gl_accounts_created'] += 1
                    continue
                name = (
                    (row.get('AccountName') or '').strip()
                    or (row.get('Name') or '').strip()
                    or f"Bank account {old_id}"
                )
                number = (row.get('AccountNumber') or '').strip()
                account = Account(
                    company=self.company,
                    name=f"{name} - {number}".strip(' -')[:255],
                    account_type='ASSET',
                    normal_balance='DEBIT',
                    parent=parent,
                    description=(
                        f"{_marker(old_id)} Created by the KGeCom migration: this bank "
                        f"account had no AccountHeadId in the old system."
                    )[:1000],
                    is_active=bool(row.get('IsActive')),
                    is_header=False,
                    code='',
                    coa_entity_type='', coa_entity_id='', coa_entity_name='',
                    reference_id='', mother_account=None, is_synced_from_mother=False,
                    created_by_user_type='BULK_IMPORT',
                    created_by_user_display_name='KGeCom Migration',
                    updated_by_user_type='BULK_IMPORT',
                    updated_by_user_display_name='KGeCom Migration',
                )
                account.save()
                self.stats['gl_accounts_created'] += 1

            self.store.record('bank_gl_accounts', old_id, str(account.pk))
            created[old_id] = account

        if self.stats['gl_accounts_created']:
            self.log(
                f"  created {self.stats['gl_accounts_created']} GL account(s) under "
                f"'{parent.name}' for bank accounts the old system never tagged"
            )
        return created

    # -------------------------------------------------- 2. sub-ledger policies

    def policy_accounts(self):
        """The AP/AR control accounts plus every vendor's own leaf account."""
        from accounting.models import Account

        targets = {}
        for old_id in (AP_CONTROL_OLD_ID, AR_CONTROL_OLD_ID):
            account = self.account_for(old_id)
            if account is not None:
                targets[account.pk] = account

        vendors = MappingStore(SUPPLIER_MODULE)
        vendors.load(SUPPLIER_ENTITY)
        leaf_pks = {
            extra.get('account_uuid')
            for extra in vendors.as_extra_dict(SUPPLIER_ENTITY).values()
            if extra.get('account_uuid')
        }
        for account in Account.objects.filter(pk__in=leaf_pks):
            targets[account.pk] = account
        return list(targets.values())

    def ensure_subledger_policies(self):
        """
        Make the subsidiary dimension real on the accounts a supplier can be
        tagged against. ``OPTIONAL``, never ``REQUIRED`` — migrated history
        predates the tag and must not fail validation for lacking one.
        """
        from accounting.subsidiary_ledger_management.models import (
            AccountSubLedgerPolicy, SubLedgerStrictness,
        )

        accounts = self.policy_accounts()
        if self.dry_run:
            self.stats['subledger_policies_created'] = len(accounts)
            return

        for account in accounts:
            _, created = AccountSubLedgerPolicy.objects.update_or_create(
                company=self.company, account=account,
                defaults={
                    'strictness': SubLedgerStrictness.OPTIONAL,
                    'allow_supplier': True,
                    'is_active': True,
                },
            )
            if created:
                self.stats['subledger_policies_created'] += 1
            else:
                self.stats['subledger_policies_updated'] += 1

        self.log(
            f"  sub-ledger policies: {self.stats['subledger_policies_created']} created, "
            f"{self.stats['subledger_policies_updated']} already present"
        )

    # -------------------------------------------------------------------- run

    def run(self):
        gl_accounts = self.ensure_gl_accounts()
        self.ensure_subledger_policies()
        return gl_accounts, self.stats
