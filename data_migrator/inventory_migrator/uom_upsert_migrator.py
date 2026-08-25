"""
Wave 3a — Erp.Unit → UnitOfMeasure.

92 units for CompanyId = 2, 79 active.

17 names are duplicated ('nos' ×3, 'Not Applicable - N/A' ×3, 'Box' ×2, 'kg' ×2 …).
All 92 migrate as separate rows on purpose: ``UnitOfMeasure`` carries no unique
constraint, and its ``Meta`` says why — legacy data has duplicate names within a
company and merging them is a destructive UoM-merge held as a separate cleanup
task. Products point at a specific ``UnitId``, so collapsing duplicates here
would silently repoint items at a unit that is not the one they were costed in.
"""
from ..base.upsert_migrator import SkipRow, UpsertMigrator


class UoMUpsertMigrator(UpsertMigrator):
    module = 'inventory_master'
    entity = 'units'
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from inventory_management.models import UnitOfMeasure
        self.model = UnitOfMeasure
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['unit']
        self.cursor.execute(
            f"SELECT UnitId, Name, ShortName, Remarks, IsActive, IsBoQUnit, "
            f"CreatedBy, CreatedDate, ModifiedBy, ModifiedDate "
            f"FROM {table} WHERE CompanyId = ? ORDER BY UnitId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['UnitId'])

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('unit has no name', unit_id=row['UnitId'])
        symbol = (row.get('ShortName') or '').strip() or name
        return {
            'company': self.company,
            'name': name[:100],
            'symbol': symbol[:100],
        }

    def locate(self, row, payload):
        """
        No re-attach by name — 17 names repeat, so a name match would bind the
        wrong unit. Only the mapping table identifies a migrated unit, and a
        lost mapping is recovered by re-importing the exported JSON artifact.
        """
        return None

    def create(self, row, payload):
        return self.model.objects.create(**payload)

    def extra_for(self, row, obj, payload):
        return {
            'unit_uuid': str(obj.pk),
            'name': payload['name'],
            'is_boq_unit': bool(row.get('IsBoQUnit')),
            'is_active_in_old': bool(row.get('IsActive')),
        }
