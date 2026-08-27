"""
Wave 2a — Accounting_CostCenterType → ProjectType **and** CostCenterType.

The old system has one table for both concepts; the old menu even labels
``/Configuration/CostCenterType`` as "Project Type". Nexora splits them:
``project_management.ProjectType`` classifies projects, ``cost_center.CostCenterType``
classifies cost centres. One old row therefore seeds one of each.

They are migrated as two independent passes over the same 22 source rows rather
than one pass writing two models, so each gets real field-level diffing instead
of a companion write that upsert logic cannot see.
"""
from ...base.upsert_migrator import SkipRow, UpsertMigrator


class _TypeMigratorBase(UpsertMigrator):
    module = 'project_cost_center'
    hash_exclude = ('ModifiedDate', 'ModifiedBy', 'CreatedDate', 'CreatedBy')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._company = None

    @property
    def company(self):
        if self._company is None:
            self._company = self.config.COMPANY
        return self._company

    def fetch_source(self):
        table = self.config.OLD_DB_TABLES['cost_center_type']
        self.cursor.execute(
            f"SELECT CostCenterTypeId, Name, IsActive, CreatedBy, CreatedDate, "
            f"ModifiedBy, ModifiedDate FROM {table} "
            f"WHERE CompanyId = ? ORDER BY CostCenterTypeId",
            (self.config.COMPANY_ID_OLD,),
        )
        columns = [c[0] for c in self.cursor.description]
        return [dict(zip(columns, row)) for row in self.cursor.fetchall()]

    def source_pk(self, row):
        return int(row['CostCenterTypeId'])

    def build_payload(self, row):
        name = (row.get('Name') or '').strip()
        if not name:
            raise SkipRow('cost centre type has no name',
                          type_id=row['CostCenterTypeId'])
        return {'company': self.company, 'type_name': name[:100]}

    def locate(self, row, payload):
        # Type names are unique within the company in this data (22 distinct
        # names for 22 rows), so name is a safe re-attach key.
        return self.model.objects.filter(
            company=self.company, type_name=payload['type_name']
        ).first()

    def create(self, row, payload):
        return self.model.objects.create(**payload)


class ProjectTypeUpsertMigrator(_TypeMigratorBase):
    entity = 'project_types'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from project_management.models import ProjectType
        self.model = ProjectType


class CostCenterTypeUpsertMigrator(_TypeMigratorBase):
    entity = 'cost_center_types'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from cost_center.models import CostCenterType
        self.model = CostCenterType
