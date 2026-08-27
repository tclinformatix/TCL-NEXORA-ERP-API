"""
Wave 1b — Chart of Accounts.

Old structure (verified for CompanyId = 2, 1825 accounts):

    Head1     4 accounts   1-digit codes   1, 2, 3, 4
    Head2    27            2-digit         11, 12, 13 …
    Head3    43            4-digit         1101, 1102 …
    Head4    65            7-digit         1101001 …
    Head5   226           10-digit         1101001001 …
    HeadGL 1460           13-digit         1101001001001 …   (leaf / posting)

Every parent sits exactly one layer up and no account parents within its own
layer, so a single ordered pass Head1 → … → HeadGL resolves the whole tree. The
previous migrator carried a multi-pass retry loop for intra-layer parents that
this data never exercises.

Codes are **regenerated** in Nexora's hierarchical format rather than carried
over — a deliberate choice, so accounts created after the migration follow the
same scheme as migrated ones. The old ``AccCode`` is preserved in
``MigrationMap.extra`` and on the account description, and the mapping is keyed
by the old **Id** (not the code) because 7 ``AccCode`` values appear twice in
HeadGL; keying by code would have silently merged them.

Differences from the migrator this replaces:
  * upserts instead of create-and-skip
  * keyed by old Id, so duplicate AccCodes stay distinct
  * survives a lost mapping file — ``locate()`` re-attaches by old id/name
  * records the 5 orphaned accounts instead of failing them
"""
from ...base.mapping_store import is_pending
from ...base.upsert_migrator import SkipRow, UpsertMigrator

LAYERS = (
    ('Head1', 1, False),
    ('Head2', 2, False),
    ('Head3', 3, False),
    ('Head4', 4, False),
    ('Head5', 5, False),
    ('HeadGL', 6, True),
)

#: First digit of the old AccCode → Nexora account type.
TYPE_BY_LEADING_DIGIT = {
    '1': 'ASSET',
    '2': 'EQUITY & LIABILITIES',
    '3': 'INCOME',
    '4': 'EXPENDITURE',
}

DEBIT_TYPES = ('ASSET', 'EXPENDITURE', 'EXPENSE')


class COAUpsertMigrator(UpsertMigrator):
    module = 'accounting_foundation'
    entity = 'accounts'

    # Codes are assigned once. Re-deriving them on update would renumber the
    # whole COA whenever an old name changed.
    update_exclude = ('created_at', 'created_by', 'code', 'parent')

    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreateDate', 'CreatedBy', 'OrderNo')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.models import Account
        self.model = Account
        self._company = None
        self._config = None
        self._levels: dict[int, int] = {}      # old id -> zero-based depth
        self._parents: dict[int, int] = {}     # old id -> old parent id

    # ------------------------------------------------------------------ setup

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    @property
    def accounting_config(self):
        if self._config is None:
            from accounting.models import CompanyAccountingConfig
            self._config = CompanyAccountingConfig.objects.filter(
                company=self.company
            ).first()
            if self._config is None:
                raise RuntimeError(
                    "No CompanyAccountingConfig for the target company. "
                    "The accounting foundation step must run before the COA."
                )
        return self._config

    # ----------------------------------------------------------------- source

    def fetch_source(self):
        rows = []
        for table, layer, is_leaf in LAYERS:
            self.cursor.execute(
                f"SELECT Id, ParentId, AccCode, AccName, OrderNo, Remarks, IsActive "
                f"FROM {table} WHERE CompanyId = ? ORDER BY AccCode",
                (self.config.COMPANY_ID_OLD,),
            )
            columns = [c[0] for c in self.cursor.description]
            for raw in self.cursor.fetchall():
                row = dict(zip(columns, raw))
                row['_layer'] = layer
                row['_is_leaf'] = is_leaf
                row['_table'] = table
                rows.append(row)
                self._parents[int(row['Id'])] = (
                    int(row['ParentId']) if row['ParentId'] else None
                )
        # Depth is the layer index; the hierarchy is strictly one level per table.
        for row in rows:
            self._levels[int(row['Id'])] = row['_layer'] - 1
        return rows

    def source_pk(self, row):
        return int(row['Id'])

    # ---------------------------------------------------------------- payload

    def build_payload(self, row):
        old_id = int(row['Id'])
        old_code = (row['AccCode'] or '').strip()
        parent_old_id = self._parents.get(old_id)

        parent = None
        if parent_old_id:
            parent_pk = self.store.get(self.entity, parent_old_id)
            if not parent_pk:
                raise SkipRow(
                    'parent account not migrated',
                    parent_old_id=parent_old_id, acc_code=old_code,
                    acc_name=row.get('AccName'),
                )
            if is_pending(parent_pk):
                # Dry run: the parent was validated but never written, so there
                # is nothing to attach to. The tree itself is proven resolvable.
                parent = None
            else:
                parent = self.model.objects.filter(pk=parent_pk).first()
                if parent is None:
                    raise SkipRow('parent account missing from target',
                                  parent_pk=parent_pk, acc_code=old_code)

        account_type = self._account_type(old_code, parent)

        return {
            'company': self.company,
            'name': (row['AccName'] or old_code or 'Unnamed').strip()[:255],
            'account_type': account_type,
            'normal_balance': 'DEBIT' if account_type in DEBIT_TYPES else 'CREDIT',
            'parent': parent,
            'description': (row.get('Remarks') or '').strip(),
            'is_active': bool(row.get('IsActive', True)),
            'is_header': not row['_is_leaf'],
        }

    @staticmethod
    def _account_type(old_code, parent):
        """
        Type comes from the leading digit of the old code, which is stable
        across all six layers (a 1xxx account is an asset at every depth).
        Children inherit from the parent when the code is unreadable.
        """
        leading = (old_code or '')[:1]
        if leading in TYPE_BY_LEADING_DIGIT:
            return TYPE_BY_LEADING_DIGIT[leading]
        if parent is not None:
            return parent.account_type
        return 'ASSET'

    # ----------------------------------------------------------------- locate

    def locate(self, row, payload):
        """
        Re-attach to an account migrated by an earlier run whose mapping was
        lost, matching ONLY on the exact ``[kgecom:<old id>]`` provenance marker.

        There is deliberately no name-based fallback. 52 old accounts share a
        (parent, name) pair with a sibling — 37 duplicated pairs in HeadGL alone,
        including four children of 50625261 all literally named '........'. An
        earlier version of this method fell back to parent+name and silently
        merged 50 distinct accounts on the first run, which would then have
        mis-posted every voucher line pointing at the swallowed ones.
        """
        marker = self._marker(int(row['Id']))
        return self.model.objects.filter(
            company=self.company, description__contains=marker
        ).first()

    @staticmethod
    def _marker(old_id):
        return f"[kgecom:{old_id}]"

    # ----------------------------------------------------------------- create

    def create(self, row, payload):
        old_id = int(row['Id'])
        old_code = (row['AccCode'] or '').strip()

        description = payload['description']
        # Keep the old code visible in the UI and give locate() something
        # stable to re-attach to if the mapping table is ever rebuilt.
        provenance = f"{self._marker(old_id)} KGeCom {old_code}"
        payload = dict(payload)
        payload['description'] = f"{description} {provenance}".strip()[:1000]

        account = self.model(
            **payload,
            # code left blank so Account.save() generates it in the company's
            # configured hierarchical format.
            code='',
            coa_entity_type='',
            coa_entity_id='',
            coa_entity_name='',
            reference_id='',
            mother_account=None,
            is_synced_from_mother=False,
            created_by_user_type='BULK_IMPORT',
            created_by_user_display_name='KGeCom Migration',
            updated_by_user_type='BULK_IMPORT',
            updated_by_user_display_name='KGeCom Migration',
        )
        account.save()
        return account

    def apply_update(self, obj, payload, changed):
        # description carries the provenance marker; merge rather than clobber.
        if 'description' in changed:
            marker = None
            for token in (obj.description or '').split():
                if token.startswith('[kgecom:'):
                    marker = token
                    break
            if marker and marker not in payload['description']:
                payload = dict(payload)
                payload['description'] = (
                    f"{payload['description']} {marker}".strip()[:1000]
                )
        return super().apply_update(obj, payload, changed)

    # ------------------------------------------------------------------ extra

    def extra_for(self, row, obj, payload):
        return {
            'old_code': (row['AccCode'] or '').strip(),
            'new_code': obj.code,
            'layer': row['_layer'],
            'is_leaf': row['_is_leaf'],
        }
