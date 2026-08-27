"""
Wave 5a — dbo.Bank → bank_management.Bank.

26 banks for CompanyId = 2, 10 active. The old table holds only a name and a
short name; every other Nexora field (SWIFT, country, address) has no source and
is left at its blank default rather than invented.
"""
from ..base.upsert_migrator import SkipRow, UpsertMigrator


class BankUpsertMigrator(UpsertMigrator):
    module = 'bank'
    entity = 'banks'
    update_exclude = ('created_at', 'created_by', 'company')
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, resolver=None, **kwargs):
        super().__init__(*args, **kwargs)
        from accounting.bank_management.models import Bank
        self.model = Bank
        self.resolver = resolver
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['bank']
        self.cursor.execute(
            f"SELECT BankId, Name, ShortName, IsActive, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY BankId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['BankId'])

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('bank has no name', bank_id=row['BankId'])

        is_active = bool(row.get('IsActive'))
        created_by = None
        if self.resolver is not None:
            # created_by is a NOT NULL FK, so an unresolvable author falls back
            # to the migration system employee rather than dropping the bank.
            created_by = self.resolver.resolve(row.get('CreatedBy'), required=True)

        return {
            'company': self.company,
            'name': name[:200],
            # short_name is NOT NULL; one bank has none, so it falls back to the
            # first word of the name rather than an invented abbreviation.
            'short_name': ((row.get('ShortName') or '').strip() or name.split()[0])[:100],
            'status': 'ACTIVE' if is_active else 'INACTIVE',
            'is_active': is_active,
            'created_by': created_by,
        }

    def locate(self, row, payload):
        """All 26 names are distinct within the company, and ``Bank`` has no
        free-text field to carry a provenance marker."""
        return self.model.objects.filter(
            company=self.company, name=payload['name'],
        ).first()

    def create(self, row, payload):
        if payload.get('created_by') is None:
            raise SkipRow('no author resolved and created_by is required',
                          bank_id=row['BankId'])
        return self.model.objects.create(**payload)

    def extra_for(self, row, obj, payload):
        return {'bank_uuid': str(obj.pk), 'name': obj.name, 'short_name': obj.short_name}
